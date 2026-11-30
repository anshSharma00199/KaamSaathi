import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, date as DateType, timedelta, timezone
import json
import os
from threading import Lock
from typing import Optional
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from app.services.assistant import build_daily_briefing, handle_voice_command, infer_missed_reason
from app.services.extractor import extract_event_and_tasks, get_local_today
from app.services.reminders import (
    build_voice_reminder_message,
    compute_remind_at_utc,
    format_ist_iso,
    get_default_reminder_time,
)


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./kaamsaathi.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()


class Event(Base):
    __tablename__ = "events"
    id = Column(String, primary_key=True, default=lambda: str(uuid4()))
    event_type = Column(String(80), nullable=False)
    event_date = Column(Date, nullable=False, default=DateType.today)
    participants = Column(Text, nullable=False, default="[]")
    details = Column(Text, nullable=False, default="")
    transcript = Column(Text, nullable=False, default="")
    priority = Column(String(20), nullable=False, default="normal")
    escalation_info = Column(Text, nullable=True)
    client_request_id = Column(String(120), nullable=True, unique=True)
    confirmed_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    tasks = relationship("Task", back_populates="event", cascade="all, delete-orphan")


class Task(Base):
    __tablename__ = "tasks"
    id = Column(String, primary_key=True, default=lambda: str(uuid4()))
    title = Column(String(240), nullable=False)
    beneficiary = Column(String(120), nullable=True)
    description = Column(Text, nullable=False, default="")
    due_date = Column(Date, nullable=True)
    original_due_date = Column(Date, nullable=True)
    rescheduled_count = Column(Integer, nullable=False, default=0)
    missed_reason = Column(String(80), nullable=True)
    priority = Column(String(20), nullable=False, default="medium")
    priority_reason = Column(Text, nullable=False, default="")
    status = Column(String(20), nullable=False, default="pending")
    completed = Column(Boolean, nullable=False, default=False)
    event_id = Column(String, ForeignKey("events.id", ondelete="CASCADE"), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    event = relationship("Event", back_populates="tasks")
    history = relationship("TaskHistory", back_populates="task", cascade="all, delete-orphan")
    reminders = relationship("Reminder", back_populates="task", cascade="all, delete-orphan")


class TaskHistory(Base):
    __tablename__ = "task_history"
    id = Column(String, primary_key=True, default=lambda: str(uuid4()))
    task_id = Column(String, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    action = Column(String(40), nullable=False)
    reason = Column(String(80), nullable=True)
    previous_due_date = Column(Date, nullable=True)
    new_due_date = Column(Date, nullable=True)
    notes = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    task = relationship("Task", back_populates="history")


class Reminder(Base):
    __tablename__ = "reminders"
    id = Column(String, primary_key=True, default=lambda: str(uuid4()))
    task_id = Column(String, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    remind_at = Column(DateTime, nullable=False)
    timezone = Column(String(40), nullable=False, default="Asia/Kolkata")
    status = Column(String(20), nullable=False, default="scheduled")
    message = Column(Text, nullable=False, default="")
    snoozed_until = Column(DateTime, nullable=True)
    last_triggered_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    task = relationship("Task", back_populates="reminders")


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"
    id = Column(String, primary_key=True, default=lambda: str(uuid4()))
    endpoint = Column(Text, nullable=False, unique=True)
    p256dh = Column(Text, nullable=False, default="")
    auth = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


def ensure_schema() -> None:
    """Create tables and add any newly introduced columns on existing databases."""
    Base.metadata.create_all(engine)
    inspector = inspect(engine)
    migrations = {
        "events": {
            "priority": "VARCHAR(20) NOT NULL DEFAULT 'normal'",
            "escalation_info": "TEXT",
            "client_request_id": "VARCHAR(120)",
        },
        "tasks": {
            "beneficiary": "VARCHAR(120)",
            "description": "TEXT NOT NULL DEFAULT ''",
            "original_due_date": "DATE",
            "rescheduled_count": "INTEGER NOT NULL DEFAULT 0",
            "missed_reason": "VARCHAR(80)",
            "priority": "VARCHAR(20) NOT NULL DEFAULT 'medium'",
            "priority_reason": "TEXT NOT NULL DEFAULT ''",
            "status": "VARCHAR(20) NOT NULL DEFAULT 'pending'",
        },
    }
    with engine.begin() as conn:
        for table_name, columns in migrations.items():
            if not inspector.has_table(table_name):
                continue
            existing = {col["name"] for col in inspector.get_columns(table_name)}
            for col_name, col_def in columns.items():
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"))


ensure_schema()


def evaluate_due_reminders(db, now_utc: Optional[datetime] = None) -> list[Reminder]:
    """Transition scheduled/snoozed reminders whose trigger time has passed to 'due'."""
    now = now_utc or datetime.now(timezone.utc).replace(tzinfo=None)
    due_items: list[Reminder] = []

    scheduled = (
        db.query(Reminder)
        .filter(Reminder.status == "scheduled", Reminder.remind_at <= now)
        .all()
    )
    for r in scheduled:
        if r.task and not r.task.completed:
            r.status = "due"
            r.last_triggered_at = now
            due_items.append(r)

    snoozed = (
        db.query(Reminder)
        .filter(Reminder.status == "snoozed", Reminder.snoozed_until <= now)
        .all()
    )
    for r in snoozed:
        if r.task and not r.task.completed:
            r.status = "due"
            r.last_triggered_at = now
            due_items.append(r)

    if due_items:
        db.commit()
    return due_items


async def _reminder_scheduler_loop():
    while True:
        try:
            db = SessionLocal()
            try:
                evaluate_due_reminders(db)
            finally:
                db.close()
        except Exception:
            pass
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(_reminder_scheduler_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="KAAMSAATHI Voice-First Assistant", version="0.2.0", lifespan=lifespan)
origins = os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class DraftIn(BaseModel):
    transcript: str = Field(min_length=1)


class TaskIn(BaseModel):
    title: str = Field(min_length=1)
    beneficiary: Optional[str] = None
    description: str = ""
    due_date: Optional[DateType] = None
    priority: str = "medium"
    priority_reason: str = ""
    status: str = "pending"


class Extraction(BaseModel):
    event_type: str = "Field visit"
    date: DateType = Field(default_factory=DateType.today)
    participants: list[str] = Field(default_factory=list)
    details: str = ""
    priority: str = "normal"
    escalation_info: Optional[str] = None
    tasks: list[TaskIn] = Field(default_factory=list)
    follow_up: Optional[str] = None
    follow_up_date: Optional[DateType] = None


class ConfirmIn(BaseModel):
    extracted: Extraction
    transcript: str
    client_request_id: Optional[str] = None


class TaskUpdate(BaseModel):
    completed: bool


class AssistantCommandIn(BaseModel):
    utterance: str = Field(min_length=1)
    context: Optional[dict] = None


class ReminderCreateIn(BaseModel):
    task_id: str
    due_date: Optional[DateType] = None
    remind_at: Optional[datetime] = None


class ReminderActionIn(BaseModel):
    action: str  # complete | snooze | reschedule | unable_to_complete
    snooze_minutes: int = 30
    new_due_date: Optional[DateType] = None
    reason: Optional[str] = None


class RescheduleIn(BaseModel):
    new_due_date: DateType
    reason: Optional[str] = None


class PushSubscribeIn(BaseModel):
    endpoint: str
    keys: dict = Field(default_factory=dict)


drafts: dict[str, str] = {}
confirmed_drafts: dict[str, str] = {}
_confirm_lock = Lock()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _parse_participants(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def event_dict(e: Event, task_ids: Optional[list[str]] = None) -> dict:
    return {
        "event_id": e.id,
        "event_type": e.event_type,
        "date": e.event_date.isoformat(),
        "participants": _parse_participants(e.participants),
        "details": e.details,
        "transcript": e.transcript,
        "priority": e.priority,
        "escalation_info": e.escalation_info,
        "confirmed_at": e.confirmed_at.isoformat(),
        "tasks": task_ids if task_ids is not None else [t.id for t in e.tasks],
    }


def task_dict(t: Task) -> dict:
    return {
        "id": t.id,
        "title": t.title,
        "beneficiary": t.beneficiary,
        "description": t.description,
        "due_date": t.due_date.isoformat() if t.due_date else None,
        "original_due_date": t.original_due_date.isoformat() if t.original_due_date else None,
        "rescheduled_count": t.rescheduled_count or 0,
        "missed_reason": t.missed_reason,
        "priority": t.priority,
        "priority_reason": t.priority_reason or "",
        "status": "completed" if t.completed else (t.status or "pending"),
        "completed": t.completed,
        "event_id": t.event_id,
        "event_type": t.event.event_type if t.event else None,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


def reminder_dict(r: Reminder) -> dict:
    return {
        "id": r.id,
        "task_id": r.task_id,
        "task_title": r.task.title if r.task else None,
        "beneficiary": r.task.beneficiary if r.task else None,
        "priority": r.task.priority if r.task else "medium",
        "due_date": r.task.due_date.isoformat() if (r.task and r.task.due_date) else None,
        "remind_at": r.remind_at.isoformat() + "Z",
        "remind_at_ist": format_ist_iso(r.remind_at),
        "timezone": r.timezone,
        "status": r.status,
        "message": r.message,
        "snoozed_until": r.snoozed_until.isoformat() + "Z" if r.snoozed_until else None,
    }


@app.get("/health")
def health():
    return {"status": "ok", "service": "kaamsaathi-api"}


@app.post("/api/drafts")
def create_draft(payload: DraftIn):
    draft_id = str(uuid4())
    drafts[draft_id] = payload.transcript
    return {"draft_id": draft_id, "transcript": payload.transcript}


@app.post("/api/drafts/{draft_id}/extract")
def extract(draft_id: str):
    transcript = drafts.get(draft_id)
    if transcript is None:
        raise HTTPException(404, "Draft not found")
    extracted = extract_event_and_tasks(transcript)
    return {
        "draft_id": draft_id,
        "extracted": extracted,
        "confidence": 0.85,
        "provider": "gemini" if os.getenv("GEMINI_API_KEY") else "contextual-multilingual",
        "warning": "Review extracted details and tasks before confirming.",
    }


@app.post("/api/drafts/{draft_id}/confirm")
def confirm(draft_id: str, payload: ConfirmIn):
    with _confirm_lock:
        db = SessionLocal()
        try:
            if payload.client_request_id:
                existing_by_req = (
                    db.query(Event).filter(Event.client_request_id == payload.client_request_id).first()
                )
                if existing_by_req:
                    return event_dict(existing_by_req)

            existing_event_id = confirmed_drafts.get(draft_id)
            if existing_event_id:
                existing_event = db.query(Event).filter(Event.id == existing_event_id).first()
                if existing_event:
                    return event_dict(existing_event)

            transcript = drafts.get(draft_id)
            if transcript is None:
                raise HTTPException(404, "Draft not found")

            e = payload.extracted
            event = Event(
                event_type=e.event_type,
                event_date=e.date,
                participants=json.dumps(e.participants or []),
                details=e.details,
                transcript=payload.transcript or transcript,
                priority=e.priority or "normal",
                escalation_info=e.escalation_info,
                client_request_id=payload.client_request_id,
            )
            db.add(event)
            db.flush()

            candidate_tasks: list[TaskIn] = []
            if e.tasks:
                candidate_tasks.extend(e.tasks)
            elif e.follow_up and e.follow_up.strip():
                candidate_tasks.append(TaskIn(title=e.follow_up.strip(), due_date=e.follow_up_date))

            task_ids: list[str] = []
            seen_tasks: set[tuple[str, str, Optional[DateType]]] = set()
            for t in candidate_tasks:
                clean_title = t.title.strip()
                if not clean_title:
                    continue
                clean_beneficiary = t.beneficiary.strip() if t.beneficiary else None
                dedupe_key = (clean_title.lower(), (clean_beneficiary or "").lower(), t.due_date)
                if dedupe_key in seen_tasks:
                    continue
                seen_tasks.add(dedupe_key)

                is_completed = (t.status or "").lower() == "completed"
                prio = (t.priority or "medium").lower()
                if prio == "urgent":
                    prio = "high"
                if prio not in ("low", "medium", "high"):
                    prio = "medium"

                task = Task(
                    title=clean_title,
                    beneficiary=clean_beneficiary,
                    description=(t.description or "").strip(),
                    due_date=t.due_date,
                    original_due_date=t.due_date,
                    priority=prio,
                    priority_reason=(t.priority_reason or "").strip(),
                    status="completed" if is_completed else "pending",
                    completed=is_completed,
                    event_id=event.id,
                )
                db.add(task)
                db.flush()
                task_ids.append(task.id)

                db.add(
                    TaskHistory(
                        task_id=task.id,
                        action="created",
                        new_due_date=t.due_date,
                        notes=f"Created from event: {event.event_type}",
                    )
                )

                if t.due_date and not is_completed:
                    remind_at = compute_remind_at_utc(t.due_date)
                    db.add(
                        Reminder(
                            task_id=task.id,
                            remind_at=remind_at,
                            timezone="Asia/Kolkata",
                            status="scheduled",
                            message=build_voice_reminder_message(clean_title, clean_beneficiary, prio),
                        )
                    )

            db.commit()
            db.refresh(event)
            drafts.pop(draft_id, None)
            confirmed_drafts[draft_id] = event.id
            return event_dict(event, task_ids)
        except HTTPException:
            db.rollback()
            raise
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


@app.get("/api/events")
def list_events():
    db = SessionLocal()
    try:
        return [event_dict(e) for e in db.query(Event).order_by(Event.confirmed_at.desc()).all()]
    finally:
        db.close()


@app.get("/api/events/{event_id}")
def get_event(event_id: str):
    db = SessionLocal()
    try:
        e = db.query(Event).filter(Event.id == event_id).first()
        if not e:
            raise HTTPException(404, "Event not found")
        return event_dict(e)
    finally:
        db.close()


@app.get("/api/tasks")
def list_tasks():
    db = SessionLocal()
    try:
        tasks = (
            db.query(Task)
            .order_by(Task.completed.asc(), Task.due_date.asc().nullslast(), Task.created_at.desc())
            .all()
        )
        return [task_dict(t) for t in tasks]
    finally:
        db.close()


@app.patch("/api/tasks/{task_id}")
def update_task(task_id: str, payload: TaskUpdate):
    db = SessionLocal()
    try:
        t = db.query(Task).filter(Task.id == task_id).first()
        if not t:
            raise HTTPException(404, "Task not found")
        t.completed = payload.completed
        t.status = "completed" if payload.completed else "pending"
        db.add(
            TaskHistory(
                task_id=t.id,
                action="completed" if payload.completed else "reopened",
                notes="Updated via task checklist",
            )
        )
        if payload.completed:
            for r in t.reminders:
                if r.status in ("scheduled", "due", "snoozed"):
                    r.status = "completed"
        db.commit()
        db.refresh(t)
        return task_dict(t)
    finally:
        db.close()


@app.get("/api/tasks/{task_id}/history")
def get_task_history(task_id: str):
    db = SessionLocal()
    try:
        t = db.query(Task).filter(Task.id == task_id).first()
        if not t:
            raise HTTPException(404, "Task not found")
        rows = (
            db.query(TaskHistory)
            .filter(TaskHistory.task_id == task_id)
            .order_by(TaskHistory.created_at.asc())
            .all()
        )
        return [
            {
                "id": h.id,
                "action": h.action,
                "reason": h.reason,
                "previous_due_date": h.previous_due_date.isoformat() if h.previous_due_date else None,
                "new_due_date": h.new_due_date.isoformat() if h.new_due_date else None,
                "notes": h.notes,
                "created_at": h.created_at.isoformat(),
            }
            for h in rows
        ]
    finally:
        db.close()


@app.post("/api/tasks/{task_id}/reschedule")
def reschedule_task(task_id: str, payload: RescheduleIn):
    db = SessionLocal()
    try:
        t = db.query(Task).filter(Task.id == task_id).first()
        if not t:
            raise HTTPException(404, "Task not found")
        prev = t.due_date
        if t.original_due_date is None:
            t.original_due_date = prev
        t.due_date = payload.new_due_date
        t.rescheduled_count = (t.rescheduled_count or 0) + 1
        if payload.reason:
            t.missed_reason = payload.reason
        db.add(
            TaskHistory(
                task_id=t.id,
                action="rescheduled",
                reason=payload.reason,
                previous_due_date=prev,
                new_due_date=payload.new_due_date,
                notes="Rescheduled via API",
            )
        )
        db.add(
            Reminder(
                task_id=t.id,
                remind_at=compute_remind_at_utc(payload.new_due_date),
                timezone="Asia/Kolkata",
                status="scheduled",
                message=build_voice_reminder_message(t.title, t.beneficiary, t.priority),
            )
        )
        db.commit()
        db.refresh(t)
        return task_dict(t)
    finally:
        db.close()


@app.get("/api/briefing")
def daily_briefing():
    db = SessionLocal()
    try:
        return build_daily_briefing(db, Event, Task)
    finally:
        db.close()


@app.post("/api/assistant/command")
def assistant_command(payload: AssistantCommandIn):
    db = SessionLocal()
    try:
        return handle_voice_command(
            db=db,
            utterance=payload.utterance,
            EventModel=Event,
            TaskModel=Task,
            TaskHistoryModel=TaskHistory,
            ReminderModel=Reminder,
            context=payload.context,
        )
    finally:
        db.close()


@app.get("/api/reminders")
def list_reminders(status: Optional[str] = None):
    db = SessionLocal()
    try:
        evaluate_due_reminders(db)
        q = db.query(Reminder)
        if status:
            q = q.filter(Reminder.status == status)
        items = q.order_by(Reminder.remind_at.asc()).all()
        return {
            "timezone": "Asia/Kolkata",
            "default_reminder_time": get_default_reminder_time().strftime("%H:%M"),
            "reminders": [reminder_dict(r) for r in items],
        }
    finally:
        db.close()


@app.post("/api/reminders")
def create_reminder(payload: ReminderCreateIn):
    db = SessionLocal()
    try:
        t = db.query(Task).filter(Task.id == payload.task_id).first()
        if not t:
            raise HTTPException(404, "Task not found")
        target_date = payload.due_date or t.due_date
        if not payload.remind_at and not target_date:
            raise HTTPException(400, "Specify a date or reminder time.")
        remind_at = payload.remind_at or compute_remind_at_utc(target_date)
        r = Reminder(
            task_id=t.id,
            remind_at=remind_at,
            timezone="Asia/Kolkata",
            status="scheduled",
            message=build_voice_reminder_message(t.title, t.beneficiary, t.priority),
        )
        db.add(r)
        db.commit()
        db.refresh(r)
        return reminder_dict(r)
    finally:
        db.close()


@app.post("/api/reminders/evaluate")
def trigger_reminder_evaluation():
    db = SessionLocal()
    try:
        due = evaluate_due_reminders(db)
        return {"due_count": len(due), "due": [reminder_dict(r) for r in due]}
    finally:
        db.close()


@app.post("/api/reminders/{reminder_id}/action")
def reminder_action(reminder_id: str, payload: ReminderActionIn):
    db = SessionLocal()
    try:
        r = db.query(Reminder).filter(Reminder.id == reminder_id).first()
        if not r:
            raise HTTPException(404, "Reminder not found")
        t = r.task
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        if payload.action == "complete":
            r.status = "completed"
            if t:
                t.completed = True
                t.status = "completed"
                db.add(TaskHistory(task_id=t.id, action="completed", notes="Completed from reminder"))
        elif payload.action == "snooze":
            r.status = "snoozed"
            r.snoozed_until = now + timedelta(minutes=max(5, payload.snooze_minutes))
            if t:
                db.add(TaskHistory(task_id=t.id, action="snoozed", notes=f"Snoozed {payload.snooze_minutes}m"))
        elif payload.action == "reschedule":
            new_date = payload.new_due_date or (get_local_today() + timedelta(days=1))
            r.status = "scheduled"
            r.remind_at = compute_remind_at_utc(new_date)
            r.snoozed_until = None
            if t:
                prev = t.due_date
                if t.original_due_date is None:
                    t.original_due_date = prev
                t.due_date = new_date
                t.rescheduled_count = (t.rescheduled_count or 0) + 1
                db.add(
                    TaskHistory(
                        task_id=t.id,
                        action="rescheduled",
                        reason=payload.reason,
                        previous_due_date=prev,
                        new_due_date=new_date,
                        notes="Rescheduled from reminder",
                    )
                )
        elif payload.action == "unable_to_complete":
            reason = payload.reason or infer_missed_reason("unable")
            r.status = "dismissed"
            if t:
                t.missed_reason = reason
                db.add(
                    TaskHistory(
                        task_id=t.id,
                        action="missed",
                        reason=reason,
                        previous_due_date=t.due_date,
                        notes="Reported unable to complete from reminder",
                    )
                )
        else:
            raise HTTPException(400, "Unsupported reminder action")

        db.commit()
        db.refresh(r)
        return reminder_dict(r)
    finally:
        db.close()


@app.get("/api/notifications/capabilities")
def notification_capabilities():
    vapid_public = os.getenv("VAPID_PUBLIC_KEY")
    vapid_private = os.getenv("VAPID_PRIVATE_KEY")
    web_push_ready = bool(vapid_public and vapid_private)
    return {
        "web_push_configured": web_push_ready,
        "vapid_public_key": vapid_public,
        "in_app_polling": True,
        "browser_notifications_supported": True,
        "note": (
            "Server-side Web Push is configured."
            if web_push_ready
            else "VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY not set; using persistent backend reminders with in-app polling, Browser Notification API, and SpeechSynthesis fallback."
        ),
    }


@app.post("/api/notifications/subscribe")
def subscribe_notifications(payload: PushSubscribeIn):
    db = SessionLocal()
    try:
        existing = db.query(PushSubscription).filter(PushSubscription.endpoint == payload.endpoint).first()
        if existing:
            return {"status": "subscribed", "id": existing.id}
        sub = PushSubscription(
            endpoint=payload.endpoint,
            p256dh=payload.keys.get("p256dh", ""),
            auth=payload.keys.get("auth", ""),
        )
        db.add(sub)
        db.commit()
        db.refresh(sub)
        return {"status": "subscribed", "id": sub.id}
    finally:
        db.close()


@app.get("/api/dashboard")
def dashboard():
    db = SessionLocal()
    try:
        events = db.query(Event).all()
        tasks = (
            db.query(Task)
            .order_by(Task.completed.asc(), Task.due_date.asc().nullslast(), Task.created_at.desc())
            .all()
        )
        today = DateType.today()
        return {
            "events_total": len(events),
            "events_today": sum(e.event_date == today for e in events),
            "tasks_total": len(tasks),
            "tasks_pending": sum(not t.completed for t in tasks),
            "tasks_completed": sum(t.completed for t in tasks),
            "recent_events": [
                event_dict(e)
                for e in sorted(events, key=lambda x: x.confirmed_at, reverse=True)[:5]
            ],
            "upcoming_tasks": [task_dict(t) for t in tasks if not t.completed][:5],
        }
    finally:
        db.close()


@app.get("/api/reports/daily")
def daily_report():
    data = dashboard()
    return {
        "date": DateType.today().isoformat(),
        "events_today": data["events_today"],
        "pending_tasks": data["tasks_pending"],
        "completed_tasks": data["tasks_completed"],
        "summary": (
            f"{data['events_today']} events recorded today, "
            f"{data['tasks_pending']} pending tasks, and {data['tasks_completed']} completed tasks."
        ),
    }
