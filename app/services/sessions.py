"""Session slot defaults, timetable lookup, late/duration rules."""
from datetime import datetime, date, time, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..config import config
from ..models import SessionSlot, TimetableEntry, Holiday, CalendarEvent, TeacherAttendance, Setting

# (shift, first start, count). Each session is 90 min. PPI 2026-2027 starts at 07:30 - set in Settings or by the timetable import.
DEFAULT_SHIFTS = [("morning", time(7, 0), 3), ("afternoon", time(14, 0), 2), ("evening", time(17, 30), 2)]
SESSION_MIN = 90
# class shifts; "weekend" classes study Saturday + Sunday only, with their own sessions
SHIFTS = {"morning": ("Morning", "ពេលព្រឹក"), "afternoon": ("Afternoon", "ពេលរសៀល"), "evening": ("Evening", "ពេលល្ងាច"),
          "weekend": ("Weekend (Sat & Sun)", "ចុងសប្តាហ៍ (សៅរ៍ និងអាទិត្យ)")}
WEEKEND_DAYS = (5, 6)
WEEKEND_DEFAULT = [(time(7, 30), time(9, 0)), (time(9, 0), time(10, 30)), (time(10, 30), time(12, 0)),
                   (time(14, 0), time(15, 30)), (time(15, 30), time(17, 0))]


def ensure_weekend_slots(db: Session) -> int:
    """One-time: add default weekend sessions (edit/delete them in Settings > Session times)."""
    if db.get(Setting, "migr_weekend_slots"):
        return 0
    n = 0
    if not db.scalar(select(SessionSlot).where(SessionSlot.shift == "weekend").limit(1)):
        for i, (a, b) in enumerate(WEEKEND_DEFAULT, 1):
            db.add(SessionSlot(shift="weekend", number=i, start=a, end=b))
            n += 1
    db.add(Setting(key="migr_weekend_slots", value="1"))
    db.commit()
    return n


def class_days(shift: str | None) -> list[int]:
    return list(WEEKEND_DAYS) if shift == "weekend" else list(range(7))


def weekend_problem(class_shift: str | None, slot_shift: str | None, weekday: int) -> str | None:
    """Weekend classes / sessions belong on Saturday or Sunday."""
    if weekday in WEEKEND_DAYS:
        return None
    if class_shift == "weekend":
        return "weekend class: only Saturday or Sunday"
    if slot_shift == "weekend":
        return "weekend sessions are only for Saturday or Sunday"
    return None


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


NO_CLASS_KINDS = ("holiday", "break", "exam")
CAL_KINDS = {"semester": "Semester / teaching term", "holiday": "Holiday (no class)", "break": "Break / vacation (no class)",
             "exam": "Exam period (no regular class)", "event": "Event (information only)"}


def calendar_events(db: Session, start: date, end: date, faculty_id: int | None = None) -> list[CalendarEvent]:
    """Events overlapping [start, end]; faculty_id given -> institute-wide + that faculty's events."""
    q = select(CalendarEvent).where(CalendarEvent.start <= end, CalendarEvent.end >= start).order_by(CalendarEvent.start)
    rows = list(db.scalars(q))
    return [e for e in rows if faculty_id is None or e.faculty_id in (None, faculty_id)]


def no_class_reason(db: Session, day: date, faculty_id: int | None = None) -> str | None:
    """Why there is no regular teaching on this day (None = normal teaching day).
    Sources: Settings > Holidays (single days) and the academic calendar."""
    h = db.scalar(select(Holiday).where(Holiday.day == day))
    if h is not None:
        return h.name or "Holiday"
    mine = lambda e: e.faculty_id is None or e.faculty_id == faculty_id  # institute-wide, or this faculty
    evs = [e for e in calendar_events(db, day, day) if mine(e)]
    for e in evs:
        if e.kind in NO_CLASS_KINDS:
            return e.name or CAL_KINDS[e.kind]
    if any(mine(e) for e in db.scalars(select(CalendarEvent).where(CalendarEvent.kind == "semester"))):
        if not any(e.kind == "semester" for e in evs):
            return "Outside the semester"
    return None


def is_holiday(db: Session, day: date, faculty_id: int | None = None) -> bool:
    return no_class_reason(db, day, faculty_id) is not None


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
        if s.shift == "weekend" and now.weekday() not in WEEKEND_DAYS:
            continue
        st, en = slot_bounds(s, now.date())
        if st - timedelta(minutes=early_min) <= now < en:
            return s
    return None


def early_until(slot: SessionSlot, now: datetime, early_min: int) -> datetime | None:
    """When check-in for this slot opens, if that is still in the future (early_min 0 = no limit)."""
    opens = slot_bounds(slot, now.date())[0] - timedelta(minutes=early_min)
    return opens if early_min and now < opens else None


def start_state(first: SessionSlot, last: SessionSlot, now: datetime, early_min: int, max_late_min: int) -> str:
    """Can a session (or double period first..last) that has no record yet be started?
    early = not open yet, now = yes, late = check-in closed but still running, over = finished."""
    if early_until(first, now, early_min):
        return "early"
    if now >= slot_bounds(last, now.date())[1]:
        return "over"
    if max_late_min and now > slot_bounds(last, now.date())[0] + timedelta(minutes=max_late_min):
        return "late"
    return "now"


def calc_late(slot_start: datetime, start: datetime, late_after_min: int | None = None) -> tuple[bool, int]:
    limit = config.late_after_min if late_after_min is None else late_after_min
    delta = int((start - slot_start).total_seconds() // 60)
    return (delta > limit, max(delta, 0))


def calc_duration_min(start: datetime, end: datetime) -> int:
    return max(int((end - start).total_seconds() // 60), 0)


def calc_early_end(slot_end: datetime, end: datetime, early_min: int | None = None) -> bool:
    limit = config.early_end_min if early_min is None else early_min
    return (slot_end - end) > timedelta(minutes=limit)


# ----------------------------------------------------------------- double periods (one scan = consecutive sessions)
def block_slots(db: Session, teacher_id: int, class_id: int, subject_id: int, day: date, first: SessionSlot) -> list[SessionSlot]:
    """first + the following timetable slots that continue the same class and subject for this teacher on this weekday
    (same shift, next session number). Returns [first] when there is no double period."""
    entries = {e.slot_id for e in db.scalars(select(TimetableEntry).where(
        TimetableEntry.teacher_id == teacher_id, TimetableEntry.weekday == day.weekday(),
        TimetableEntry.class_id == class_id, TimetableEntry.subject_id == subject_id))}
    by_key = {(s.shift, s.number): s for s in db.scalars(select(SessionSlot))}
    out, cur = [first], first
    while True:
        nxt = by_key.get((cur.shift, cur.number + 1))
        if nxt is None or nxt.id not in entries or nxt.start < cur.end:
            return out
        out.append(nxt)
        cur = nxt


def end_slot(db: Session, rec: TeacherAttendance) -> SessionSlot:
    return db.get(SessionSlot, rec.end_slot_id or rec.slot_id)


def record_bounds(db: Session, rec: TeacherAttendance) -> tuple[datetime, datetime]:
    """Scheduled start of the first slot .. scheduled end of the last slot this record covers."""
    return (datetime.combine(rec.day, db.get(SessionSlot, rec.slot_id).start),
            datetime.combine(rec.day, end_slot(db, rec).end))


def covered_slot_ids(db: Session, rec: TeacherAttendance) -> set[int]:
    first, last = db.get(SessionSlot, rec.slot_id), end_slot(db, rec)
    if last.id == first.id:
        return {first.id}
    return {s.id for s in db.scalars(select(SessionSlot).where(
        SessionSlot.shift == first.shift, SessionSlot.number >= first.number, SessionSlot.number <= last.number))}


def records_by_slot(db: Session, teacher_id: int, day: date) -> dict[int, TeacherAttendance]:
    """{slot_id: record} for every slot covered by the teacher's records that day (double periods map both slots)."""
    out = {}
    for r in db.scalars(select(TeacherAttendance).where(TeacherAttendance.teacher_id == teacher_id, TeacherAttendance.day == day)):
        for sid in covered_slot_ids(db, r):
            out.setdefault(sid, r)
    return out


def slot_text(db: Session, rec: TeacherAttendance) -> str:
    return rec.slots_label
