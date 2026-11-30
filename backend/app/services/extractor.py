from __future__ import annotations

from datetime import date as DateType, datetime, timedelta
import json
import logging
import os
import re
from typing import Optional
from zoneinfo import ZoneInfo

import httpx

logger = logging.getLogger("kaamsaathi.extractor")


WEEKDAYS = {
    "monday": 0,
    "somvar": 0,
    "somwar": 0,
    "tuesday": 1,
    "mangalvar": 1,
    "mangalwar": 1,
    "wednesday": 2,
    "budhvar": 2,
    "budhwar": 2,
    "thursday": 3,
    "guruvar": 3,
    "guruwar": 3,
    "veervar": 3,
    "brihaspativar": 3,
    "friday": 4,
    "shukravar": 4,
    "shukrawar": 4,
    "saturday": 5,
    "shanivar": 5,
    "shaniwar": 5,
    "sunday": 6,
    "ravivar": 6,
    "raviwar": 6,
    "itwar": 6,
    "itvaar": 6,
    "सोमवार": 0,
    "मंगलवार": 1,
    "बुधवार": 2,
    "गुरुवार": 3,
    "शुक्रवार": 4,
    "शनिवार": 5,
    "रविवार": 6,
    "इतवार": 6,
}

NON_NAME_WORDS = {
    "aaj", "kal", "parso", "abhi", "main", "mai", "hum", "uske", "unke", "iske",
    "unki", "uski", "mera", "meri", "mere", "family", "parivar", "pregnant",
    "woman", "mahila", "bachche", "bachcha", "child", "baby", "mother", "maa",
    "asha", "anm", "worker", "doctor", "nurse", "did", "didi", "ghar", "house",
    "home", "hospital", "aspataal", "clinic", "center", "centre", "school",
    "vaccination", "teekakaran", "checkup", "check-up", "anc", "pnc", "visit",
    "follow", "followup", "follow-up", "pending", "complete", "completed",
    "urgent", "emergency", "severe", "pain", "dard", "status", "card", "report",
    "koi", "task", "kaam", "nahi", "turant", "dobara", "phir", "again", "next",
    "today", "tomorrow", "yesterday", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "somvar", "mangalvar",
    "budhvar", "guruvar", "shukravar", "shanivar", "ravivar", "itwar", "field",
    "activity", "recorded", "inform", "informed", "call", "kaha", "kiya", "gayi",
    "gaya", "raha", "rahi", "hai", "hain", "tha", "thi", "the", "aur", "and",
    "medicine", "dawai", "dawa", "nutrition", "poshan", "awareness", "register",
    # Devanagari stopwords
    "आज", "कल", "परसों", "अभी", "मैं", "हम", "उसके", "उनके", "इसके", "उनकी",
    "उसकी", "उन्हें", "मेरा", "मेरी", "मेरे", "परिवार", "गर्भवती", "महिला",
    "बच्चे", "बच्चा", "माँ", "आशा", "घर", "अस्पताल", "टीकाकरण", "जांच",
    "फॉलो", "अप", "पेंडिंग", "पूरा", "दर्द", "कोई", "काम", "नहीं", "तुरंत",
    "दोबारा", "फिर", "और", "राशन", "प्रॉब्लम", "गवर्नमेंट", "स्कीम", "योजना",
    "जानकारी", "चाहिए", "इस", "चीज", "करना", "करनी", "किया", "गयी", "गई",
    "गया", "रहा", "रही", "है", "हैं", "था", "थी", "थे", "विजिट", "दवाई",
}

NEGATION_PATTERNS = [
    r"\bkoi\s+(?:pending\s+)?(?:task|follow[- ]?up|kaam)\s+nahi\b",
    r"\bno\s+(?:pending\s+)?(?:task|tasks|follow[- ]?up|follow[- ]?ups)\b",
    r"\bnothing\s+pending\b",
    r"\bfollow[- ]?up\s+(?:is\s+)?not\s+(?:needed|required)\b",
    r"\bnot\s+required\b",
    r"\bzaroorat\s+nahi\b",
    r"कोई\s+(?:पेंडिंग\s+)?(?:टास्क|काम|फॉलो\s*अप)\s+नहीं",
]

COMPLETION_PATTERNS = [
    r"\bcomplete\s+ho\s+gaya\b",
    r"\bcompleted\b",
    r"\bpoora\s+ho\s+gaya\b",
    r"\bho\s+gaya\s+hai\b",
    r"\bdone\b",
    r"पूरा\s+हो\s+गया",
    r"हो\s+गया\s+है",
    r"कंप्लीट\s+हो\s+गया",
]

HIGH_PRIORITY_PATTERNS = [
    r"\bsevere\s+(?:abdominal\s+)?pain\b",
    r"\babdominal\s+pain\b",
    r"\btez\s+dard\b",
    r"\bbahut\s+dard\b",
    r"\bpet\s+mein\s+(?:tez\s+)?dard\b",
    r"\bbleeding\b",
    r"\bkhoon\b",
    r"\bunconscious\b",
    r"\bbehosh\b",
    r"\bemergency(?:\s+referral)?\b",
    r"\brefer(?:ral|red)?\s+(?:to\s+)?hospital\b",
    r"\bserious\b",
    r"\bcritical\b",
    r"\bhigh\s+fever\b",
    r"\btez\s+bukhar\b",
    r"\bconvulsion\b",
    r"\bdaura\b",
    r"\bseizure\b",
    r"\bdifficulty\s+breathing\b",
    r"\bbreathing\s+difficulty\b",
    r"\bsaans\s+(?:lene\s+mein\s+)?(?:dikkat|takleef|pareshani)\b",
    r"\bturant\s+hospital\b",
    r"\bimmediately\s+hospital\b",
    r"\bimmediately\b",
    r"\bambulance\b",
    r"\b108\b",
    r"\b102\b",
    r"तेज\s+दर्द",
    r"बहुत\s+दर्द",
    r"खून",
    r"बेहोश",
    r"सांस\s+लेने\s+में\s+(?:दिक्कत|तकलीफ|परेशानी)",
    r"तुरंत\s+अस्पताल",
    r"तेज\s+बुखार",
]

MEDIUM_PRIORITY_PATTERNS = [
    r"\b(?:vaccination|teekakaran|vaccine)\b",
    r"\banc\b",
    r"\bpnc\b",
    r"\bcheck[- ]?up\b",
    r"\bmissed\b",
    r"\boverdue\b",
    r"\bpending\b",
    r"\b(?:medicine|dawai|dawa|tablet|iron|ifa)\b",
    r"\b(?:stock[- ]?out|unavailable|nahi\s+mili|shortage)\b",
    r"\b(?:nutrition|poshan|malnutrition|kuposhan|anemia|weight)\b",
    r"\b(?:fever|bukhar)\b",
    r"\b(?:verification|verify)\b",
    r"टीकाकरण",
    r"वैक्सीनेशन",
    r"पेंडिंग",
    r"बाकी\s+है",
    r"दवाई",
    r"बुखार",
    r"जांच",
]

LOW_PRIORITY_PATTERNS = [
    r"\b(?:awareness|jagrukta|counseling|counselling|samjhaya|meeting|session)\b",
    r"\b(?:register|record|report|form|card\s+update|documentation|administrative)\b",
    r"\b(?:ration\s+scheme|scheme\s+information|yojana|jankari)\b",
    r"\b(?:routine\s+monitoring|routine\s+check|general\s+visit)\b",
    r"राशन",
    r"स्कीम",
    r"योजना",
    r"जानकारी",
    r"रजिस्टर",
]

FUTURE_ACTION_PATTERNS = [
    r"\bfollow[- ]?up\b",
    r"\bpending\b",
    r"\bkarna\s+hai\b",
    r"\bkarni\s+hai\b",
    r"\bkarne\s+hai\b",
    r"\bjaana\s+hai\b",
    r"\bjana\s+hai\b",
    r"\bmilna\s+hai\b",
    r"\bbhejna\s+hai\b",
    r"\bdena\s+hai\b",
    r"\bdeni\s+hai\b",
    r"\bbatana\s+hai\b",
    r"\bbataani\s+hai\b",
    r"\bsamjhana\s+hai\b",
    r"\bdilana\s+hai\b",
    r"\bcheck\s+karna\b",
    r"\bcall\s+karna\b",
    r"\bvisit\s+karna\b",
    r"\bvisit\s+again\b",
    r"\bcheck\s+again\b",
    r"\bupdate\s+karna\b",
    r"\bverify\s+karna\b",
    r"\bprovide\b",
    r"\bverify\b",
    r"\brevisit\b",
    r"\bdobara\b",
    r"\bdubara\b",
    r"\bphir\s+se\b",
    r"\bneed\s+to\b",
    r"\bhave\s+to\b",
    r"\bmust\b",
    r"\bschedule\b",
    r"\bremind\b",
    r"\bdue\b",
    r"\bunavailable\b",
    r"\bnahi\s+mili\b",
    # Devanagari future/action patterns
    r"फॉलो\s*अप",
    r"करना\s+है",
    r"करनी\s+है",
    r"जाना\s+है",
    r"देना\s+है",
    r"देनी\s+है",
    r"बताना\s+है",
    r"बाकी\s+है",
    r"पेंडिंग",
    r"जानकारी\s+चाहिए",
    r"दोबारा",
]

NAME_STOP_FOLLOWERS = (
    r"(?:ke\s+(?:ghar|bachche|bachcha|child|baby|paas|yahan|liye)|"
    r"ka\s+(?:anc|check[- ]?up|follow[- ]?up|vaccination|teekakaran|visit|call|status|dawai|medicine)|"
    r"ki\s+(?:anc|check[- ]?up|vaccination|visit|dawai|medicine)|"
    r"ko\s+(?:kal|aaj|parso|call|visit|follow|milna|bhejna|inform|check|dawai|medicine)|"
    r"के\s+(?:घर|बच्चे|बच्चा|पास|यहाँ|लिए)|"
    r"का\s+(?:चेकअप|फॉलो|टीकाकरण|विजिट|कॉल)|"
    r"की\s+(?:जांच|दवाई|मदद)|"
    r"को\s+(?:कल|आज|परसों|कॉल|विजिट|जानकारी))"
)


def get_local_today(tz_name: str = "Asia/Kolkata") -> DateType:
    try:
        return datetime.now(ZoneInfo(tz_name)).date()
    except Exception:
        return DateType.today()


def parse_due_date(text: str, reference_date: DateType) -> Optional[DateType]:
    """Extract an explicit or relative due date from text without inventing one."""
    low = text.lower()

    iso_match = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", low)
    if iso_match:
        try:
            return DateType(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        except ValueError:
            pass

    dmy_match = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b", low)
    if dmy_match:
        try:
            return DateType(int(dmy_match.group(3)), int(dmy_match.group(2)), int(dmy_match.group(1)))
        except ValueError:
            pass

    for day_name, target_wd in WEEKDAYS.items():
        pat = rf"\b{day_name}\b" if day_name.isascii() else re.escape(day_name)
        if re.search(pat, low):
            days_ahead = (target_wd - reference_date.weekday()) % 7
            if days_ahead == 0:
                days_ahead = 7
            return reference_date + timedelta(days=days_ahead)

    if re.search(r"\b(?:day after tomorrow|parso|parson)\b|परसों", low):
        return reference_date + timedelta(days=2)

    if re.search(r"\btomorrow\b", low) or re.search(r"\bkal\b(?!\s+(?:gayi|gaya|tha|thi|the|kiya|hui|hua))", low) or re.search(r"(?<!\S)कल(?!\S)", low):
        return reference_date + timedelta(days=1)

    if re.search(r"\b(?:next week|agle hafte|agle week)\b", low):
        return reference_date + timedelta(days=7)

    if re.search(r"\b(?:today|aaj)\b", low) and re.search(r"\b(?:karna hai|call|visit|follow[- ]?up|check|turant|immediately)\b", low):
        if not re.search(r"\b(?:gayi|gaya|kiya|tha|thi)\b", low):
            return reference_date

    return None


def _clean_name(candidate: str) -> Optional[str]:
    words = [w for w in re.split(r"\s+", candidate.strip()) if w]
    if not words:
        return None
    filtered = []
    for w in words:
        if w.lower().strip(".,!?") in NON_NAME_WORDS:
            filtered = []
        else:
            filtered.append(w.strip(".,!?"))
    if not filtered:
        return None
    name = " ".join(filtered[-2:])
    if len(name) < 2 or name.lower() in NON_NAME_WORDS:
        return None
    return name[:1].upper() + name[1:]


def extract_beneficiaries(text: str) -> list[str]:
    """Extract likely beneficiary/person names from Hindi, Hinglish, and English text."""
    names: list[str] = []
    seen: set[str] = set()

    patterns = [
        rf"\b([A-Za-z][A-Za-z]+(?:\s+[A-Za-z][A-Za-z]+)?)\s+{NAME_STOP_FOLLOWERS}",
        rf"([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+)?)\s+{NAME_STOP_FOLLOWERS}",
        r"\b(?:visited|visit|call|check|for|with|meet)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\b",
    ]
    for pat in patterns:
        for m in re.finditer(pat, text, re.IGNORECASE):
            cleaned = _clean_name(m.group(1))
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                names.append(cleaned)
    return names


def infer_generic_beneficiary(text: str) -> Optional[str]:
    """Return a non-invented generic identifier when a person's name is absent."""
    low = text.lower()
    if re.search(r"\b(?:pregnant\s+woman|garbhvati\s+mahila)\b", low):
        return "Pregnant woman"
    if re.search(r"\b(?:bachche|bachcha|child|infant|baby)\b", low):
        return "Child"
    if re.search(r"\b(?:mother|maa|mahila|woman)\b", low):
        return "Mother"
    if re.search(r"\b(?:family|parivar|household)\b", low):
        return "Household"
    return None


def _split_clauses(transcript: str) -> list[str]:
    sentences = [s.strip() for s in re.split(r"[.।!?\n;]+", transcript) if s.strip()]
    clauses: list[str] = []
    for sent in sentences:
        parts = re.split(r"\s*,\s*|\s+(?:aur|and|और)\s+", sent, flags=re.IGNORECASE)
        for part in parts:
            p = part.strip()
            if p:
                clauses.append(p)
    return clauses


def _is_negated_or_completed_only(clause: str) -> bool:
    low = clause.lower()
    if any(re.search(p, low) for p in NEGATION_PATTERNS):
        return True
    has_completion = any(re.search(p, low) for p in COMPLETION_PATTERNS)
    has_future = any(re.search(p, low) for p in FUTURE_ACTION_PATTERNS)
    return has_completion and not has_future


def _has_future_task_signal(clause: str) -> bool:
    low = clause.lower()
    if _is_negated_or_completed_only(low):
        return False
    return any(re.search(p, low) for p in FUTURE_ACTION_PATTERNS)


def _infer_action_title(clause: str, beneficiary: Optional[str]) -> str:
    low = clause.lower()
    topic = None
    if re.search(r"\b(?:vaccination|teekakaran|vaccine)\b|टीकाकरण|वैक्सीनेशन", low):
        topic = "child vaccination" if re.search(r"\b(?:bachche|bachcha|child|baby)\b|बच्चे|बच्चा", low) else "vaccination"
    elif re.search(r"\banc\b", low):
        topic = "ANC check-up"
    elif re.search(r"\bpnc\b", low):
        topic = "PNC check-up"
    elif re.search(r"\b(?:medicine|dawai|dawa|tablet|iron|ifa)\b|दवाई", low):
        topic = "medicine availability"
    elif re.search(r"\b(?:nutrition|poshan|malnutrition|kuposhan)\b|पोषण", low):
        topic = "nutrition follow-up"
    elif re.search(r"\b(?:register|record|report|form|documentation)\b|रजिस्टर", low):
        topic = "documentation update"
    elif re.search(r"\b(?:ration\s+scheme|scheme\s+information|yojana|jankari)\b|राशन|स्कीम|योजना|जानकारी", low):
        topic = "government ration scheme information" if re.search(r"\b(?:ration|राशन)\b|राशन", low) else "scheme information"
    elif re.search(r"\b(?:check[- ]?up|status|check)\b|जांच", low):
        topic = "status check"

    if re.search(r"\bcall\b", low):
        base = f"Call {beneficiary}" if beneficiary else "Follow-up call"
        return f"{base} regarding {topic}" if topic else base

    if re.search(r"\b(?:visit|dobara|ghar)\b", low):
        base = f"Follow-up visit to {beneficiary}" if beneficiary else "Follow-up visit"
        return f"{base} for {topic}" if topic else base

    if re.search(r"\b(?:check|status)\b", low) and topic:
        return f"Check {beneficiary}'s {topic}" if beneficiary else f"Check {topic}"

    if topic:
        return f"Follow up with {beneficiary} on {topic}" if beneficiary else f"Follow up on {topic}"

    if beneficiary:
        return f"Follow up with {beneficiary}"

    cleaned = clause.strip()
    return cleaned[:120] if len(cleaned) <= 120 else cleaned[:117] + "..."


def assess_priority_with_reason(text: str, full_context: str = "") -> tuple[str, str]:
    """Assess task priority (low, medium, high) with an explicit contextual explanation."""
    combined = f"{text} {full_context}".lower()
    clause_low = text.lower()

    if any(re.search(p, combined) for p in HIGH_PRIORITY_PATTERNS):
        return (
            "high",
            "Potential medical emergency, severe symptoms, or immediate safety risk; delay may cause serious harm.",
        )

    # Low-priority routine documentation / general info unless paired with urgent/service-gap signals
    if any(re.search(p, clause_low) for p in LOW_PRIORITY_PATTERNS) and not re.search(
        r"\b(?:pending|overdue|missed|shortage|unavailable|vaccination|anc|pnc)\b", clause_low
    ):
        return (
            "low",
            "Routine documentation, general scheme information, or non-urgent administrative follow-up.",
        )

    if any(re.search(p, clause_low) for p in MEDIUM_PRIORITY_PATTERNS):
        return (
            "medium",
            "Important health or beneficiary service follow-up (e.g., vaccination, ANC, medicine, or verification) without immediate danger.",
        )

    if any(re.search(p, combined) for p in LOW_PRIORITY_PATTERNS):
        return (
            "low",
            "Non-urgent administrative or informational activity with low risk from short delay.",
        )

    if any(re.search(p, combined) for p in MEDIUM_PRIORITY_PATTERNS):
        return (
            "medium",
            "Pending beneficiary follow-up requiring timely attention.",
        )

    return (
        "low",
        "General non-urgent follow-up; priority defaulted conservatively to low as no severe or time-critical risk was detected.",
    )


def assess_priority(text: str, full_context: str = "") -> str:
    prio, _ = assess_priority_with_reason(text, full_context)
    return prio


def _detect_escalation(transcript: str) -> tuple[bool, Optional[str]]:
    low = transcript.lower()
    if not any(re.search(p, low) for p in HIGH_PRIORITY_PATTERNS):
        return False, None

    actions: list[str] = []
    if re.search(r"\b(?:hospital|aspataal)\b", low):
        actions.append("Advised immediate hospital transfer")
    if re.search(r"\b(?:asha|anm)\b", low):
        actions.append("ASHA/health worker informed")
    if re.search(r"\b(?:ambulance|108|102)\b", low):
        actions.append("Emergency transport / helpline referenced")
    action_summary = "; ".join(actions) if actions else "Immediate medical escalation required"
    safety_note = "Urgent medical situation: ensure immediate in-person clinical/hospital care (do not rely on AI advice)."
    return True, f"{action_summary}. {safety_note}"


def _try_llm_extraction(transcript: str, ref_date: DateType) -> Optional[dict]:
    """Optionally use Gemini API when GEMINI_API_KEY is configured."""
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return None
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    prompt = (
        f"You are an AI assistant for community health fieldworkers (ASHA/ANM). "
        f"Today's date is {ref_date.isoformat()} ({ref_date.strftime('%A')}).\n"
        "Analyze the entire field activity transcript (Hindi, Hinglish, or English) and return ONLY valid JSON with this exact schema:\n"
        "{\n"
        '  "event_type": "string",\n'
        '  "date": "YYYY-MM-DD",\n'
        '  "participants": ["string"],\n'
        '  "details": "original transcript or concise summary",\n'
        '  "priority": "normal | urgent",\n'
        '  "escalation_info": "string or null",\n'
        '  "tasks": [\n'
        '    {"title": "concise action-oriented title", "beneficiary": "name or generic identifier or null", '
        '"description": "string", "due_date": "YYYY-MM-DD or null", "priority": "low | medium | high", '
        '"priority_reason": "short contextual explanation for priority", "status": "pending"}\n'
        "  ]\n"
        "}\n"
        "Rules:\n"
        "- Only create tasks if a future action or follow-up is genuinely required.\n"
        "- Do not create tasks for completed activities with no unresolved issue.\n"
        "- Priority rules: high = medical emergency/severe symptoms/immediate risk; "
        "medium = pending vaccination/missed check-up/ANC overdue/medicine shortage/nutrition follow-up; "
        "low = routine awareness/admin/non-urgent monitoring.\n"
        "- Do not invent beneficiary names or due dates.\n"
        f"Transcript: {transcript}"
    )
    try:
        resp = httpx.post(
            url,
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=12.0,
        )
        resp.raise_for_status()
        data = resp.json()
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_text)
        if isinstance(parsed, dict) and "tasks" in parsed:
            return parsed
    except Exception as exc:
        logger.warning("LLM extraction failed, falling back to contextual analyzer: %s", exc)
        return None
    return None


def _normalize_and_apply_safety_rules(result: dict, transcript: str, ref_date: DateType) -> dict:
    """Enforce safety-oriented priority rules, valid schema, and no hallucinated tasks/dates."""
    is_urgent, escalation_info = _detect_escalation(transcript)
    if is_urgent:
        result["priority"] = "urgent"
        result["escalation_info"] = result.get("escalation_info") or escalation_info
    else:
        result["priority"] = result.get("priority") or "normal"

    low = transcript.lower()
    if any(re.search(p, low) for p in NEGATION_PATTERNS):
        result["tasks"] = []

    normalized_tasks: list[dict] = []
    seen_keys: set[tuple[str, str, Optional[str]]] = set()
    for t in result.get("tasks") or []:
        title = (t.get("title") or "").strip()
        if not title:
            continue
        prio = (t.get("priority") or "medium").lower()
        if prio == "urgent":
            prio = "high"
        if prio not in ("low", "medium", "high"):
            prio = "medium"
        # Safety floor: never downgrade an urgent/severe symptom task below high
        priority_reason = (t.get("priority_reason") or "").strip()
        if is_urgent:
            prio = "high"
            if not priority_reason:
                priority_reason = (
                    "Serious symptoms or potential emergency requiring immediate in-person medical evaluation/referral."
                )
        elif not priority_reason:
            _, priority_reason = assess_priority_with_reason(
                f"{title} {t.get('description') or ''}", transcript
            )
        beneficiary = t.get("beneficiary")
        beneficiary = beneficiary.strip() if isinstance(beneficiary, str) and beneficiary.strip() else None
        due_date = t.get("due_date") or None
        key = (title.lower(), (beneficiary or "").lower(), due_date)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        normalized_tasks.append({
            "title": title,
            "beneficiary": beneficiary,
            "description": (t.get("description") or "").strip(),
            "due_date": due_date,
            "priority": prio,
            "priority_reason": priority_reason,
            "status": "pending",
        })

    result["tasks"] = normalized_tasks
    result["date"] = result.get("date") or ref_date.isoformat()
    result["details"] = result.get("details") or transcript.strip()
    result["participants"] = result.get("participants") or []
    first = normalized_tasks[0] if normalized_tasks else None
    result["follow_up"] = first["title"] if first else None
    result["follow_up_date"] = first["due_date"] if first else None

    # Conversational clarification: only ask when a non-urgent task has no due date
    # and the user didn't explicitly say no date / no pending task.
    clarification_question = None
    if normalized_tasks and not is_urgent:
        undated = [t for t in normalized_tasks if not t["due_date"]]
        if len(undated) == 1:
            who = undated[0]["beneficiary"] or "is kaam"
            clarification_question = (
                f"{who} ka follow-up kab karna hai? Kal, kisi specific din, ya jab aap available hon?"
            )
    result["clarification_needed"] = clarification_question is not None
    result["clarification_question"] = clarification_question
    return result


def extract_event_and_tasks(transcript: str, reference_date: Optional[DateType] = None) -> dict:
    """Extract structured event details and follow-up tasks from Hindi/Hinglish/English text."""
    ref_date = reference_date or get_local_today()
    text = transcript.strip()

    llm_result = _try_llm_extraction(text, ref_date)
    if llm_result is not None:
        return _normalize_and_apply_safety_rules(llm_result, text, ref_date)

    low = text.lower()
    is_urgent, escalation_info = _detect_escalation(text)
    participants = extract_beneficiaries(text)

    if is_urgent:
        event_type = "Urgent medical escalation"
    elif re.search(r"\b(?:ghar|house|home|visit|visited|gayi|gaya)\b|घर|विजिट", low):
        event_type = "Household visit"
    elif re.search(r"\b(?:vaccination|teekakaran|anc|pnc|check[- ]?up)\b", low):
        event_type = "Health check-up / immunization"
    elif re.search(r"\bcall\b", low):
        event_type = "Phone follow-up"
    elif re.search(r"\b(?:awareness|jagrukta|meeting|session)\b", low):
        event_type = "Community awareness"
    else:
        event_type = "Field activity"

    global_no_tasks = any(re.search(p, low) for p in NEGATION_PATTERNS)
    clauses = _split_clauses(text)
    raw_tasks: list[dict] = []

    if not global_no_tasks:
        default_beneficiary = participants[0] if len(participants) == 1 else infer_generic_beneficiary(text)

        for clause in clauses:
            if not _has_future_task_signal(clause):
                continue

            clause_names = extract_beneficiaries(clause)
            beneficiary = clause_names[0] if clause_names else (
                infer_generic_beneficiary(clause) or default_beneficiary
            )
            due_date = parse_due_date(clause, ref_date)
            priority, priority_reason = assess_priority_with_reason(clause, text)
            title = _infer_action_title(clause, beneficiary)

            raw_tasks.append({
                "title": title,
                "beneficiary": beneficiary,
                "description": clause,
                "due_date": due_date.isoformat() if due_date else None,
                "priority": priority,
                "priority_reason": priority_reason,
                "status": "pending",
            })

        # Ensure unresolved emergency / severe-symptom inputs always produce an immediate High-priority action
        # unless the worker already completed immediate hospital referral & ASHA notification.
        already_escalated_fully = bool(
            re.search(r"\b(?:hospital|aspataal)\b", low)
            and re.search(r"\b(?:asha|anm)\b", low)
            and re.search(r"\b(?:inform\s+kiya|kaha|referred|sent)\b", low)
        )
        if is_urgent and not raw_tasks and not already_escalated_fully:
            ben = participants[0] if participants else infer_generic_beneficiary(text)
            raw_tasks.append({
                "title": f"Ensure immediate medical evaluation / referral for {ben}" if ben else "Ensure immediate medical evaluation / referral",
                "beneficiary": ben,
                "description": text,
                "due_date": ref_date.isoformat(),
                "priority": "high",
                "priority_reason": "Serious symptoms or emergency detected; immediate in-person clinical evaluation/referral is required.",
                "status": "pending",
            })

    merged_tasks: list[dict] = []
    by_beneficiary: dict[str, int] = {}
    prio_rank = {"low": 0, "medium": 1, "high": 2}

    for t in raw_tasks:
        b_key = (t["beneficiary"] or "").lower()
        if b_key and b_key in by_beneficiary:
            idx = by_beneficiary[b_key]
            existing = merged_tasks[idx]
            if not existing["due_date"] and t["due_date"]:
                existing["due_date"] = t["due_date"]
            if existing["title"].startswith("Follow up with") and not t["title"].startswith("Follow up with"):
                if "regarding" not in t["title"] and "for" not in t["title"] and " on " in existing["title"]:
                    topic_part = existing["title"].split(" on ", 1)[1]
                    t["title"] = f"{t['title']} ({topic_part})"
                existing["title"] = t["title"]
            if t["description"] not in existing["description"]:
                existing["description"] = f"{existing['description']}; {t['description']}"
            if prio_rank.get(t["priority"], 1) > prio_rank.get(existing["priority"], 1):
                existing["priority"] = t["priority"]
        else:
            if b_key:
                by_beneficiary[b_key] = len(merged_tasks)
            merged_tasks.append(t)

    result = {
        "event_type": event_type,
        "date": ref_date.isoformat(),
        "participants": participants,
        "details": text,
        "priority": "urgent" if is_urgent else "normal",
        "escalation_info": escalation_info,
        "tasks": merged_tasks,
    }
    return _normalize_and_apply_safety_rules(result, text, ref_date)
