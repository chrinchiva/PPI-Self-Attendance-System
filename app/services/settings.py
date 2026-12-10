"""DB-backed settings (editable from dashboard AND Telegram). Env values are only the first-run defaults."""
from dataclasses import dataclass
from sqlalchemy.orm import Session
from ..config import config
from ..models import Setting

DEFAULTS = {
    "late_after_min": config.late_after_min,
    "early_end_min": config.early_end_min,
    "location_max_age_sec": config.location_max_age_sec,
    "min_accuracy_m": config.min_accuracy_m,
    "remind_before_min": 10,
    "autoclose_grace_min": 30,
    "attendance_lock_hours": 24,
    "auto_approve_invited": 1,
    "notify_head": 1,
    "reminders_enabled": 1,
    "student_default_absent": 0,
}
LABELS = {
    "late_after_min": ("Late after (min)", "Teacher is marked late when checking in later than this after session start"),
    "early_end_min": ("Early end (min)", "Flag check-out earlier than this before session end"),
    "location_max_age_sec": ("Max location age (s)", "Reject older Telegram locations"),
    "min_accuracy_m": ("Min GPS accuracy (m)", "Flag check-ins with worse accuracy"),
    "remind_before_min": ("Remind before session (min)", "Telegram reminder before a session starts"),
    "autoclose_grace_min": ("Auto-close grace (min)", "Forgotten check-outs close this long after session end"),
    "attendance_lock_hours": ("Student attendance lock (h)", "Teacher can edit student attendance this long after the session"),
    "auto_approve_invited": ("Auto-approve invited teachers", "1 = teacher joining via invite link is approved immediately"),
    "notify_head": ("Notify faculty head", "1 = tell the head when a teacher is missing/leave requested"),
    "reminders_enabled": ("Telegram reminders", "1 = send automatic reminders"),
    "student_default_absent": ("Students start as Absent", "1 = students are Absent until they check in by QR/location or the teacher marks them; 0 = start as Present"),
}


@dataclass
class Rules:
    late_after_min: int
    early_end_min: int
    location_max_age_sec: int
    min_accuracy_m: float
    remind_before_min: int
    autoclose_grace_min: int
    attendance_lock_hours: int
    auto_approve_invited: bool
    notify_head: bool
    reminders_enabled: bool
    student_default_absent: bool = False


def _num(v, d):
    try:
        f = float(v)
        return int(f) if float(d).is_integer() and f.is_integer() else f
    except (TypeError, ValueError):
        return d


def get_all(db: Session) -> dict:
    raw = {s.key: s.value for s in db.query(Setting).all()}
    return {k: _num(raw.get(k, d), d) for k, d in DEFAULTS.items()}


def get_rules(db: Session) -> Rules:
    v = get_all(db)
    return Rules(**{**v, "auto_approve_invited": bool(v["auto_approve_invited"]), "notify_head": bool(v["notify_head"]),
                    "reminders_enabled": bool(v["reminders_enabled"]),
                    "student_default_absent": bool(v["student_default_absent"])})


def set_value(db: Session, key: str, value) -> None:
    if key not in DEFAULTS:
        raise KeyError(key)
    row = db.get(Setting, key)
    if row:
        row.value = str(value)
    else:
        db.add(Setting(key=key, value=str(value)))
    db.commit()


def get_text(db: Session, key: str, default: str = "") -> str:
    row = db.get(Setting, key)
    return row.value if row else default


def set_text(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value))
    db.commit()
