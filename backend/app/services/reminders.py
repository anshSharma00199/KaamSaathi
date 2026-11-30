from __future__ import annotations

from datetime import date as DateType, datetime, time as TimeType, timedelta, timezone
import os
from typing import Optional
from zoneinfo import ZoneInfo


IST_ZONE = ZoneInfo("Asia/Kolkata")


def get_default_reminder_time() -> TimeType:
    """Return configurable default reminder time in Asia/Kolkata (default 09:00)."""
    raw = os.getenv("DEFAULT_REMINDER_TIME", "09:00")
    try:
        hour_s, min_s = raw.split(":", 1)
        return TimeType(int(hour_s), int(min_s))
    except Exception:
        return TimeType(9, 0)


def compute_remind_at_utc(due_date: DateType, remind_time: Optional[TimeType] = None) -> datetime:
    """Convert a local Asia/Kolkata date + time into naive UTC datetime for DB storage."""
    t = remind_time or get_default_reminder_time()
    local_dt = datetime.combine(due_date, t, tzinfo=IST_ZONE)
    return local_dt.astimezone(timezone.utc).replace(tzinfo=None)


def format_ist_iso(utc_dt: Optional[datetime]) -> Optional[str]:
    if not utc_dt:
        return None
    aware_utc = utc_dt.replace(tzinfo=timezone.utc)
    return aware_utc.astimezone(IST_ZONE).isoformat()


def build_voice_reminder_message(
    title: str,
    beneficiary: Optional[str] = None,
    priority: str = "medium",
) -> str:
    """Build a natural Hindi/Hinglish reminder message for voice/push notifications."""
    if priority == "high":
        who = f"{beneficiary}: " if beneficiary else ""
        return (
            f"IMMEDIATE ACTION REQUIRED ({who}{title}). "
            "Do not wait for a routine reminder; ensure immediate in-person medical evaluation or referral."
        )
    if beneficiary:
        return (
            f"Namaste! Aaj aapko {beneficiary} se judaa kaam karna hai: {title}. "
            "Kripya status check karein."
        )
    return f"Namaste! Yaad dilana hai: {title}. Kripya status check karein."
