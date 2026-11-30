from __future__ import annotations

from datetime import date as DateType, datetime, timedelta, timezone
import re
from typing import Any, Optional

from app.services.extractor import extract_beneficiaries, get_local_today, parse_due_date
from app.services.reminders import (
    build_voice_reminder_message,
    compute_remind_at_utc,
    get_default_reminder_time,
)


MISSED_REASON_PATTERNS = [
    (r"\b(?:koi\s+nahi\s+mila|ghar\s+par\s+nahi|unavailable|nahi\s+mile|not\s+at\s+home)\b", "Beneficiary unavailable"),
    (r"\b(?:transport|bus|auto|gaadi|vehicle|rasta)\b", "Transportation problem"),
    (r"\b(?:declined|mana\s+kar|refused|inkaar)\b", "Beneficiary declined"),
    (r"\b(?:emergency|hospital|aspataal)\b", "Emergency elsewhere"),
    (r"\b(?:center\s+band|service\s+unavailable|vaccine\s+nahi|stock\s+nahi)\b", "Service unavailable"),
    (r"\b(?:bimar|sick|busy|time\s+nahi|worker)\b", "Worker unavailable"),
]


def infer_missed_reason(text: str) -> str:
    low = text.lower()
    for pat, label in MISSED_REASON_PATTERNS:
        if re.search(pat, low):
            return label
    return "Other reason"


def build_daily_briefing(db: Any, EventModel: Any, TaskModel: Any, reference_date: Optional[DateType] = None) -> dict:
    today = reference_date or get_local_today()
    pending_tasks = (
        db.query(TaskModel)
        .filter(TaskModel.completed == False)  # noqa: E712
        .order_by(TaskModel.due_date.asc().nullslast(), TaskModel.created_at.desc())
        .all()
    )

    high_priority = [t for t in pending_tasks if (t.priority or "").lower() == "high"]
    overdue = [t for t in pending_tasks if t.due_date and t.due_date < today]
    due_today = [t for t in pending_tasks if t.due_date == today]
    upcoming = [t for t in pending_tasks if t.due_date and t.due_date > today]
    missed_prev = [t for t in pending_tasks if t.missed_reason]

    parts = []
    total_today_focus = len(due_today) + len(overdue)
    if not pending_tasks:
        spoken = "Good morning. Aaj aapka koi pending task nahi hai."
    else:
        parts.append(f"Good morning. Aaj aapke {len(pending_tasks)} pending tasks hain.")
        if high_priority:
            parts.append(f"{len(high_priority)} high-priority case hai.")
        if overdue:
            parts.append(f"{len(overdue)} overdue tasks hain.")
        if due_today:
            parts.append(f"{len(due_today)} tasks aaj scheduled hain.")
        if high_priority:
            parts.append(f"Sabse pehle urgent case ({high_priority[0].title}) ko complete karein.")
        elif overdue:
            parts.append(f"Pehle overdue task ({overdue[0].title}) par dhyan dein.")
        spoken = " ".join(parts)

    def _brief_item(t: Any) -> dict:
        return {
            "id": t.id,
            "title": t.title,
            "beneficiary": t.beneficiary,
            "due_date": t.due_date.isoformat() if t.due_date else None,
            "priority": t.priority,
            "missed_reason": t.missed_reason,
        }

    return {
        "date": today.isoformat(),
        "total_pending": len(pending_tasks),
        "today_focus_count": total_today_focus,
        "spoken_summary": spoken,
        "high_priority": [_brief_item(t) for t in high_priority],
        "overdue": [_brief_item(t) for t in overdue],
        "due_today": [_brief_item(t) for t in due_today],
        "upcoming": [_brief_item(t) for t in upcoming[:5]],
        "missed_previously": [_brief_item(t) for t in missed_prev],
    }


def _match_tasks_by_text(tasks: list[Any], utterance: str) -> list[Any]:
    low = utterance.lower()
    names = extract_beneficiaries(utterance)
    matched: list[Any] = []

    for t in tasks:
        score = 0
        if t.beneficiary and t.beneficiary.lower() in low:
            score += 3
        for n in names:
            if t.beneficiary and n.lower() == t.beneficiary.lower():
                score += 4
            elif n.lower() in (t.title or "").lower():
                score += 2
        for word in re.findall(r"[a-z]{4,}", low):
            if word in {"task", "complete", "kar", "karo", "karna", "monday", "friday", "sunday", "tomorrow", "reminder"}:
                continue
            if word in (t.title or "").lower():
                score += 1
        if score > 0:
            matched.append((score, t))

    matched.sort(key=lambda pair: pair[0], reverse=True)
    if not matched:
        return []
    top_score = matched[0][0]
    return [t for s, t in matched if s == top_score]


def handle_voice_command(
    db: Any,
    utterance: str,
    EventModel: Any,
    TaskModel: Any,
    TaskHistoryModel: Any,
    ReminderModel: Any,
    context: Optional[dict] = None,
    reference_date: Optional[DateType] = None,
) -> dict:
    """Interpret a Hindi/Hinglish/English voice command and execute real DB actions."""
    today = reference_date or get_local_today()
    text = utterance.strip()
    low = text.lower()
    ctx = context or {}

    # 1. Contextual confirmation for a pending missed-task reschedule ("Haan")
    if ctx.get("pending_action") == "reschedule_missed" and ctx.get("task_id"):
        if re.search(r"\b(?:haan|yes|ok|thik|theek|kar\s+do|set\s+kar)\b", low):
            task = db.query(TaskModel).filter(TaskModel.id == ctx["task_id"]).first()
            if task:
                new_date = parse_due_date(text, today) or (today + timedelta(days=1))
                prev_date = task.due_date
                if task.original_due_date is None:
                    task.original_due_date = prev_date
                task.due_date = new_date
                task.rescheduled_count = (task.rescheduled_count or 0) + 1
                db.add(
                    TaskHistoryModel(
                        task_id=task.id,
                        action="rescheduled",
                        reason=task.missed_reason,
                        previous_due_date=prev_date,
                        new_due_date=new_date,
                        notes=f"Rescheduled via voice: {text}",
                    )
                )
                remind_at = compute_remind_at_utc(new_date)
                db.add(
                    ReminderModel(
                        task_id=task.id,
                        remind_at=remind_at,
                        timezone="Asia/Kolkata",
                        status="scheduled",
                        message=build_voice_reminder_message(task.title, task.beneficiary, task.priority),
                    )
                )
                db.commit()
                def_t = get_default_reminder_time().strftime("%H:%M")
                return {
                    "intent": "rescheduled",
                    "reply": f"Thik hai, {task.title} ko {new_date.isoformat()} ({def_t} IST) ke liye reschedule kar diya hai.",
                    "task_id": task.id,
                    "new_due_date": new_date.isoformat(),
                }

    # 2. Conversational Reports (backed by real DB records)
    if re.search(r"\b(?:kitne|how\s+many)\b.*\b(?:ghar|house|visit)\b", low) and not re.search(r"\b(?:kal|tomorrow)\b", low):
        count = (
            db.query(EventModel)
            .filter(EventModel.event_date == today)
            .count()
        )
        return {
            "intent": "report",
            "reply": f"Aaj aapne {count} field/household events record kiye hain.",
            "data": {"events_today": count, "date": today.isoformat()},
        }

    if re.search(r"\b(?:kal|tomorrow)\b.*\b(?:kitne|how\s+many)\b.*\b(?:ghar|jaana|visit|task)\b", low):
        tomorrow = today + timedelta(days=1)
        count = (
            db.query(TaskModel)
            .filter(TaskModel.completed == False, TaskModel.due_date == tomorrow)  # noqa: E712
            .count()
        )
        return {
            "intent": "report",
            "reply": f"Kal ({tomorrow.isoformat()}) aapke {count} scheduled tasks hain.",
            "data": {"tomorrow_tasks": count, "date": tomorrow.isoformat()},
        }

    if re.search(r"\b(?:week|hafte)\b.*\b(?:vaccination|teekakaran)\b.*\b(?:complete|hue|done)\b", low):
        week_start = today - timedelta(days=today.weekday())
        tasks = db.query(TaskModel).filter(TaskModel.completed == True).all()  # noqa: E712
        vax_done = [
            t for t in tasks
            if "vaccin" in (t.title or "").lower()
            and t.created_at
            and t.created_at.date() >= week_start
        ]
        return {
            "intent": "report",
            "reply": f"Is week {len(vax_done)} vaccination tasks complete hue hain.",
            "data": {"vaccination_completed_this_week": len(vax_done)},
        }

    if re.search(r"\b(?:overdue|baaki|late)\b.*\b(?:task|kaam)\b|\bkaun\s+se\s+task\s+overdue\b", low):
        overdue = (
            db.query(TaskModel)
            .filter(TaskModel.completed == False, TaskModel.due_date < today)  # noqa: E712
            .all()
        )
        if not overdue:
            return {"intent": "report", "reply": "Abhi koi overdue task nahi hai.", "data": {"overdue": []}}
        titles = ", ".join(t.title for t in overdue[:3])
        return {
            "intent": "report",
            "reply": f"Aapke {len(overdue)} overdue tasks hain: {titles}.",
            "data": {"overdue": [{"id": t.id, "title": t.title, "due_date": t.due_date.isoformat()} for t in overdue]},
        }

    if re.search(r"\blast\s+kab\b|\bkab\s+baat\b", low):
        names = extract_beneficiaries(text)
        if names:
            target = names[0]
            events = db.query(EventModel).order_by(EventModel.event_date.desc()).all()
            matched_ev = next(
                (e for e in events if target.lower() in (e.transcript or "").lower() or target.lower() in (e.participants or "").lower()),
                None,
            )
            if matched_ev:
                return {
                    "intent": "report",
                    "reply": f"{target} se judi aakhiri activity {matched_ev.event_date.isoformat()} ko record hui thi.",
                    "data": {"beneficiary": target, "last_date": matched_ev.event_date.isoformat()},
                }
            return {
                "intent": "report",
                "reply": f"{target} ke liye abhi tak koi record nahi mila.",
                "data": {"beneficiary": target, "last_date": None},
            }

    if re.search(r"\b(?:kitne|how\s+many)\b.*\b(?:pending|follow[- ]?up)\b", low):
        pending_count = db.query(TaskModel).filter(TaskModel.completed == False).count()  # noqa: E712
        return {
            "intent": "report",
            "reply": f"Abhi total {pending_count} follow-up tasks pending hain.",
            "data": {"pending_tasks": pending_count},
        }

    if re.search(r"\b(?:report\s+bana|daily\s+report)\b", low):
        ev_today = db.query(EventModel).filter(EventModel.event_date == today).count()
        pending_c = db.query(TaskModel).filter(TaskModel.completed == False).count()  # noqa: E712
        done_c = db.query(TaskModel).filter(TaskModel.completed == True).count()  # noqa: E712
        return {
            "intent": "report",
            "reply": f"Aaj ka report: {ev_today} events recorded, {pending_c} pending tasks, aur {done_c} completed tasks.",
            "data": {"events_today": ev_today, "pending_tasks": pending_c, "completed_tasks": done_c},
        }

    # 3. Daily Briefing / Task Listing
    if re.search(
        r"\b(?:aaj\s+(?:ka\s+kaam|mujhe\s+kya)|mere\s+(?:saare\s+|pending\s+)?kaam\s+batao|sabse\s+urgent|kal\s+ke\s+kaam)\b",
        low,
    ):
        briefing = build_daily_briefing(db, EventModel, TaskModel, today)
        return {"intent": "briefing", "reply": briefing["spoken_summary"], "data": briefing}

    pending_tasks = db.query(TaskModel).filter(TaskModel.completed == False).all()  # noqa: E712

    # 4. Missed / Unable to Complete
    if re.search(r"\b(?:nahi\s+ho\s+paayi|koi\s+nahi\s+mila|unable\s+to\s+complete|visit\s+missed|not\s+completed)\b", low):
        reason = infer_missed_reason(text)
        matches = _match_tasks_by_text(pending_tasks, text)
        target_task = matches[0] if matches else (pending_tasks[0] if len(pending_tasks) == 1 else None)
        if not target_task:
            return {
                "intent": "clarify",
                "reply": "Kaunsa task complete nahi ho paaya? Kripya beneficiary ya task ka naam batayein.",
            }
        target_task.missed_reason = reason
        db.add(
            TaskHistoryModel(
                task_id=target_task.id,
                action="missed",
                reason=reason,
                previous_due_date=target_task.due_date,
                notes=text,
            )
        )
        db.commit()
        return {
            "intent": "missed_recorded",
            "reply": f"Samajh gayi ({reason}). Kya aap kal dobara jaana chahti hain?",
            "context": {"pending_action": "reschedule_missed", "task_id": target_task.id},
            "task_id": target_task.id,
            "reason": reason,
        }

    # 5. Voice Task Completion
    if re.search(r"\b(?:complete\s+kar\s+do|mark\s+complete|done\s+kar|ho\s+gaya\s+task)\b", low):
        matches = _match_tasks_by_text(pending_tasks, text)
        if not matches:
            return {
                "intent": "not_found",
                "reply": "Is naam ka koi pending task nahi mila.",
            }
        if len(matches) > 1:
            return {
                "intent": "confirm_needed",
                "reply": f"Mujhe {len(matches)} milte-julte tasks mile hain. Kaunsa complete karna hai?",
                "options": [{"id": t.id, "title": t.title, "beneficiary": t.beneficiary} for t in matches[:4]],
            }
        target = matches[0]
        if (target.priority or "").lower() == "high" and not ctx.get("confirmed_high_risk"):
            return {
                "intent": "confirm_needed",
                "reply": f"Yeh high-priority task hai ({target.title}). Kya aap sure hain ki isse complete mark karna hai?",
                "context": {"confirm_complete_task_id": target.id, "confirmed_high_risk": True},
                "options": [{"id": target.id, "title": target.title}],
            }
        target.completed = True
        target.status = "completed"
        db.add(
            TaskHistoryModel(
                task_id=target.id,
                action="completed",
                notes=f"Completed via voice command: {text}",
            )
        )
        db.commit()
        return {
            "intent": "task_completed",
            "reply": f"Shabaash! '{target.title}' ko complete mark kar diya hai.",
            "task_id": target.id,
        }

    # 6. Voice Reschedule
    if re.search(r"\b(?:reschedule|next\s+\w+\s+kar\s+dena|shift\s+kar)\b", low) or (
        parse_due_date(text, today) is not None and re.search(r"\b(?:ye\s+task|task\s+ko)\b", low)
    ):
        new_date = parse_due_date(text, today)
        if not new_date:
            return {
                "intent": "clarify",
                "reply": "Is task ko kis din ke liye reschedule karna hai?",
            }
        matches = _match_tasks_by_text(pending_tasks, text)
        target = matches[0] if matches else (pending_tasks[0] if pending_tasks else None)
        if not target:
            return {"intent": "not_found", "reply": "Reschedule karne ke liye koi pending task nahi mila."}
        prev_date = target.due_date
        if target.original_due_date is None:
            target.original_due_date = prev_date
        target.due_date = new_date
        target.rescheduled_count = (target.rescheduled_count or 0) + 1
        db.add(
            TaskHistoryModel(
                task_id=target.id,
                action="rescheduled",
                previous_due_date=prev_date,
                new_due_date=new_date,
                notes=text,
            )
        )
        db.add(
            ReminderModel(
                task_id=target.id,
                remind_at=compute_remind_at_utc(new_date),
                timezone="Asia/Kolkata",
                status="scheduled",
                message=build_voice_reminder_message(target.title, target.beneficiary, target.priority),
            )
        )
        db.commit()
        return {
            "intent": "rescheduled",
            "reply": f"'{target.title}' ko {new_date.isoformat()} ke liye reschedule aur reminder set kar diya hai.",
            "task_id": target.id,
            "new_due_date": new_date.isoformat(),
        }

    # 7. Reminder request
    if re.search(r"\b(?:reminder\s+chahiye|yaad\s+dila)\b", low):
        matches = _match_tasks_by_text(pending_tasks, text)
        target = matches[0] if matches else (pending_tasks[0] if pending_tasks else None)
        if not target:
            return {"intent": "not_found", "reply": "Reminder set karne ke liye koi pending task nahi mila."}
        target_date = parse_due_date(text, today) or target.due_date or (today + timedelta(days=1))
        remind_at = compute_remind_at_utc(target_date)
        db.add(
            ReminderModel(
                task_id=target.id,
                remind_at=remind_at,
                timezone="Asia/Kolkata",
                status="scheduled",
                message=build_voice_reminder_message(target.title, target.beneficiary, target.priority),
            )
        )
        db.commit()
        def_t = get_default_reminder_time().strftime("%H:%M")
        return {
            "intent": "reminder_set",
            "reply": f"Thik hai, '{target.title}' ke liye {target_date.isoformat()} ko {def_t} IST ka reminder set kar diya hai.",
            "task_id": target.id,
        }

    # 8. Fallback: treat as a field activity to capture & extract
    return {
        "intent": "capture_activity",
        "reply": "Samajh gayi, main is field activity ko record aur analyze kar rahi hoon.",
        "transcript": text,
    }
