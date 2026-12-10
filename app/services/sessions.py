"""Session slot defaults, timetable lookup, late/duration rules."""
from datetime import datetime, date, time, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..config import config
from ..models import SessionSlot, TimetableEntry, Holiday

# (shift, first start, count). Each session is 90 min. Morning start is an ASSUMPTION (edit in Settings).
DEFAULT_SHIFTS = [("morning", time(7, 0), 3), ("afternoon", time(14, 0), 2), ("evening", time(17, 30), 2)]
SESSION_MIN = 90


def now_local() -> datetime:
    return datetime.now(config.tz).replace(tzinfo=None)


def seed_slots(db: Session, session_min: int = SESSION_MIN) -> int:
    if db.scalar(select(SessionSlot).limit(1)):
        return 0
    n = 0
    for shift, start, count in DEFAULT_SHIFTS:
        cur = datetime.combine(date.today(), start)
        for i in range(1, count + 1):
            end = cur + timedelta(minutes=session_min)
            db.add(SessionSlot(shift=shift, number=i, start=cur.time(), end=end.time()))
            cur, n = end, n + 1
    db.commit()
    return n


def is_holiday(db: Session, day: date) -> bool:
    return db.scalar(select(Holiday).where(Holiday.day == day)) is not None


def slot_bounds(slot: SessionSlot, day: date) -> tuple[datetime, datetime]:
    return datetime.combine(day, slot.start), datetime.combine(day, slot.end)


def todays_entries(db: Session, teacher_id: int, day: date):
    """Timetable entries for this teacher today, ordered by slot start."""
    q = (select(TimetableEntry, SessionSlot)
         .join(SessionSlot, SessionSlot.id == TimetableEntry.slot_id)
         .where(TimetableEntry.teacher_id == teacher_id, TimetableEntry.weekday == day.weekday())
         .order_by(SessionSlot.start))
    return list(db.execute(q).all())


def current_slot(db: Session, now: datetime, early_min: int = 15) -> SessionSlot | None:
    """Slot that is running now (or starts within early_min minutes)."""
    for s in db.scalars(select(SessionSlot).order_by(SessionSlot.start)):
        st, en = slot_bounds(s, now.date())
        if st - timedelta(minutes=early_min) <= now < en:
            return s
    return None


def calc_late(slot_start: datetime, start: datetime, late_after_min: int | None = None) -> tuple[bool, int]:
    limit = config.late_after_min if late_after_min is None else late_after_min
    delta = int((start - slot_start).total_seconds() // 60)
    return (delta > limit, max(delta, 0))


def calc_duration_min(start: datetime, end: datetime) -> int:
    return max(int((end - start).total_seconds() // 60), 0)


def calc_early_end(slot_end: datetime, end: datetime, early_min: int | None = None) -> bool:
    limit = config.early_end_min if early_min is None else early_min
    return (slot_end - end) > timedelta(minutes=limit)
