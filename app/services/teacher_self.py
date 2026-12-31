"""Teachers correct their own information and timetable in Telegram.

Allowed only while the admin's switch is open (rule "teacher_edit") AND the admin has not verified this teacher yet
(Teacher.locked_at). Every change is written to the audit log and marks the teacher as "changed" for the admin.
"""
from __future__ import annotations

import hashlib
import html
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AuditLog, ClassGroup, SessionSlot, Subject, Teacher, TimetableEntry
from . import info_change as ic, outreach as orc, seats, sessions as ss, settings as cfgs

FIELDS = ("name", "name_km", "gender", "dob", "phone", "email", "position", "degree", "specialty", "address", "photo")
REQUIRED = ("name",)
_LEN = {"position": 80, "degree": 80, "specialty": 150, "address": 250}


def is_open(db: Session) -> bool:
    return cfgs.get_rules(db).teacher_edit


def why_not(db: Session, t: Teacher | None) -> str | None:
    """None = may edit, else the message key: not_approved | adm_locked | te_closed."""
    if t is None or t.status != "approved":
        return "not_approved"
    if t.admin_locked:
        return "adm_locked"
    return None if is_open(db) else "te_closed"


def _log(db: Session, t: Teacher, action: str, entity: str, eid: int | None, detail: str) -> None:
    db.add(AuditLog(at=ss.now_local(), actor=f"teacher:{t.teacher_code}", action=action, entity=entity, entity_id=eid,
                    detail=detail[:1000]))
    t.edited_at = ss.now_local()


# ------------------------------------------------------------------ information
def parse(field: str, text: str):
    """Typed text -> value to store; None = not valid."""
    if field in ("name", "name_km"):
        return seats.clean_name(text)
    if field in _LEN:
        s = " ".join((text or "").split())
        return s[:_LEN[field]] or None
    v = ic.parse_value(field, text) if field in ("gender", "dob", "phone", "email") else None
    return date.fromisoformat(v) if v and field == "dob" else v


def set_field(db: Session, t: Teacher, field: str, value) -> bool:
    if why_not(db, t) or field not in FIELDS or not value:
        return False
    old = getattr(t, field)
    if old != value:
        setattr(t, field, value)
        _log(db, t, "update", "teacher", t.id, "photo" if field == "photo" else f"{field}: {old or '-'} -> {value}")
        db.commit()
    return True


# ------------------------------------------------------------------ timetable
def entries(db: Session, t: Teacher) -> list[tuple[TimetableEntry, SessionSlot]]:
    return list(db.execute(select(TimetableEntry, SessionSlot).join(SessionSlot, SessionSlot.id == TimetableEntry.slot_id)
                           .where(TimetableEntry.teacher_id == t.id).order_by(TimetableEntry.weekday, SessionSlot.start)).all())


def own_entry(db: Session, t: Teacher, eid: int) -> TimetableEntry | None:
    e = db.get(TimetableEntry, eid)
    return e if e is not None and e.teacher_id == t.id else None


def started_today(db: Session, e: TimetableEntry, now: datetime | None = None) -> bool:
    """Today's session that already began stays as it is, so a missed class cannot be removed afterwards."""
    now = now or ss.now_local()
    return e.weekday == now.weekday() and now >= datetime.combine(now.date(), db.get(SessionSlot, e.slot_id).start)


def slots_for(db: Session, weekday: int) -> list[SessionSlot]:
    return [s for s in db.scalars(select(SessionSlot).order_by(SessionSlot.start))
            if s.shift != "weekend" or weekday in ss.WEEKEND_DAYS]


def classes_for(db: Session, faculty_id: int, weekday: int, slot: SessionSlot) -> list[ClassGroup]:
    """Active classes of the department that can have this session (weekend classes only on weekend days);
    classes of the same shift first."""
    rows = db.scalars(select(ClassGroup).where(ClassGroup.active.is_(True), ClassGroup.faculty_id == faculty_id)
                      .order_by(ClassGroup.year, ClassGroup.name)).all()
    return sorted((c for c in rows if not ss.weekend_problem(c.shift, slot.shift, weekday)), key=lambda c: c.shift != slot.shift)


def subjects_for(db: Session, c: ClassGroup, all_years: bool = False) -> list[Subject]:
    q = select(Subject).where(Subject.faculty_id == c.faculty_id).order_by(Subject.year, Subject.name)
    rows = [] if all_years else db.scalars(q.where(Subject.year.in_([0, c.year]))).all()
    return list(rows or db.scalars(q).all())


def taken(db: Session, weekday: int, slot_id: int, ignore=()) -> dict[int, TimetableEntry]:
    """{class_id: entry} of the classes that already have a lesson then."""
    return {e.class_id: e for e in db.scalars(select(TimetableEntry).where(
        TimetableEntry.weekday == weekday, TimetableEntry.slot_id == slot_id)) if e.id not in ignore}


def mine(db: Session, t: Teacher, weekday: int, slot_id: int, ignore=()) -> list[TimetableEntry]:
    """This teacher's lessons at that time (several = a joint class)."""
    return [e for e in db.scalars(select(TimetableEntry).where(
        TimetableEntry.teacher_id == t.id, TimetableEntry.weekday == weekday, TimetableEntry.slot_id == slot_id)) if e.id not in ignore]


def _subject_name(db: Session, subject_id: int) -> str:
    j = db.get(Subject, subject_id)
    return j.name.strip().lower() if j else ""


def joint(db: Session, t: Teacher, e: TimetableEntry) -> list[TimetableEntry]:
    """The other classes taught together with this one: same time, same subject, same room."""
    name = _subject_name(db, e.subject_id)
    return [x for x in mine(db, t, e.weekday, e.slot_id, {e.id}) if x.room == e.room and _subject_name(db, x.subject_id) == name]


def save_entry(db: Session, t: Teacher, eid: int, weekday: int, slot_id: int, class_id: int, subject_id: int,
               now: datetime | None = None) -> tuple[str, str]:
    """Add (eid 0) or change one weekly lesson. Returns (code, detail): ok | te_started | te_busy | te_taken | te_bad | why_not().

    Joint class (several classes, one lesson): a new time or subject applies to all of its classes; changing the class
    changes only that one. Adding a class with the same subject at the same time makes a joint class."""
    now = now or ss.now_local()
    no = why_not(db, t)
    if no:
        return no, ""
    slot, j = db.get(SessionSlot, slot_id), db.get(Subject, subject_id)
    e = own_entry(db, t, eid) if eid else None
    if slot is None or j is None or not 0 <= weekday <= 6 or (eid and e is None):
        return "te_bad", ""
    if e is not None and started_today(db, e, now):
        return "te_started", ""
    name = j.name.strip().lower()
    plan = [(e, class_id, subject_id)]  # (entry or None, class, subject)
    if e is not None and e.class_id == class_id:
        for x in joint(db, t, e):
            sid = x.subject_id
            if _subject_name(db, sid) != name:  # new subject: the same one in the other class's department
                k = db.get(ClassGroup, x.class_id)
                sid = next((s.id for s in db.scalars(select(Subject).where(Subject.faculty_id == k.faculty_id))
                            if s.name.strip().lower() == name), 0)
            plan.append((x, x.class_id, sid))
    ids = {x.id for x, _, _ in plan if x is not None}
    others, used = mine(db, t, weekday, slot_id, ids), taken(db, weekday, slot_id, ids)
    for _, cid, sid in plan:
        c, s = db.get(ClassGroup, cid), db.get(Subject, sid)
        if c is None or not c.active or s is None or s.faculty_id != c.faculty_id or ss.weekend_problem(c.shift, slot.shift, weekday):
            return "te_bad", ""
        if cid in used:
            o = db.get(Teacher, used[cid].teacher_id)
            return "te_taken", o.name if o else "?"
    if any(_subject_name(db, x.subject_id) != name for x in others):
        return "te_busy", ""
    moved = e is None or (e.weekday, e.slot_id) != (weekday, slot_id)
    room = e.room if e is not None else None
    if others and moved:
        room = others[0].room  # joins a lesson that already has its room
    elif room and moved and db.scalar(select(TimetableEntry.id).where(
            TimetableEntry.weekday == weekday, TimetableEntry.slot_id == slot_id, TimetableEntry.room == room,
            TimetableEntry.id.not_in(ids))):
        room = None  # somebody else has that room at the new time
    for x, cid, sid in plan:
        before = _describe(db, x) if x is not None else "new"
        if x is None:
            x = TimetableEntry(teacher_id=t.id)
            db.add(x)
        x.weekday, x.slot_id, x.class_id, x.subject_id, x.room = weekday, slot_id, cid, sid, room
        db.flush()
        after = _describe(db, x)
        if before != after:
            _log(db, t, "create" if before == "new" else "update", "timetable", x.id, f"{before} -> {after}")
    db.commit()
    return "ok", ""


def remove_entry(db: Session, t: Teacher, eid: int, now: datetime | None = None) -> str:
    no = why_not(db, t)
    if no:
        return no
    e = own_entry(db, t, eid)
    if e is None:
        return "te_bad"
    if started_today(db, e, now):
        return "te_started"
    _log(db, t, "delete", "timetable", e.id, _describe(db, e))
    db.delete(e)
    db.commit()
    return "ok"


def _describe(db: Session, e: TimetableEntry) -> str:
    from .schedule_view import DAYS_EN
    s, c, j = db.get(SessionSlot, e.slot_id), db.get(ClassGroup, e.class_id), db.get(Subject, e.subject_id)
    return f"{DAYS_EN[e.weekday]} {s.label if s else '?'} {c.name if c else '?'} {j.name if j else '?'}"


# ------------------------------------------------------------------ admin
def set_open(db: Session, value: bool, tell: bool = False) -> int:
    """The switch. tell = also message every teacher who may edit now. Returns how many were told."""
    cfgs.set_value(db, "teacher_edit", int(value))
    if not (value and tell):
        return 0
    rows = [t for t in orc.linked_teachers(db) if not t.admin_locked]
    for t in rows:
        orc.queue(db, t.telegram_id, "✏️ សូមពិនិត្យ និងកែព័ត៌មាន និងថ្នាក់បង្រៀនរបស់អ្នក៖ 👤 ព័ត៌មានខ្ញុំ" if t.lang == "km" else
                  "✏️ Please check and correct your information and your classes: 👤 My profile", ref="tedit")
    db.commit()
    return len(rows)


def fingerprint(db: Session, t: Teacher) -> str:
    """Changes when the information or the timetable changes: an admin can only verify what was on the screen."""
    v = [str(getattr(t, f) or "") for f in FIELDS] + [t.teacher_code, str(t.faculty_id)]
    v += [f"{e.weekday}.{e.slot_id}.{e.class_id}.{e.subject_id}" for e, _ in entries(db, t)]
    return hashlib.sha256(repr(v).encode()).hexdigest()[:16]


def to_verify(db: Session, faculty_id: int = 0) -> list[Teacher]:
    """Not verified yet; the ones who changed something first (newest on top)."""
    q = select(Teacher).where(Teacher.status == "approved", Teacher.locked_at.is_(None))
    if faculty_id:
        q = q.where(Teacher.faculty_id == faculty_id)
    return sorted(db.scalars(q.order_by(Teacher.name)), key=lambda t: -(t.edited_at.timestamp() if t.edited_at else 0))


def verify(db: Session, t: Teacher, now: datetime | None = None) -> bool:
    if t.admin_locked:
        return False
    t.locked_at = t.verified_at = now or ss.now_local()
    if t.telegram_id:
        orc.queue(db, t.telegram_id, ("✅ អ្នកគ្រប់គ្រងបានផ្ទៀងផ្ទាត់ព័ត៌មាន និងថ្នាក់បង្រៀនរបស់អ្នកហើយ។ 🔒 អ្នកមិនអាចកែដោយខ្លួនឯងទៀតទេ។"
                                      if t.lang == "km" else "✅ The admin verified your information and classes. 🔒 You can no longer "
                                      "change them yourself.") + f"\n\n<b>{html.escape(t.name)}</b>", ref="tedit")
    db.commit()
    return True


def unlock(db: Session, t: Teacher) -> bool:
    if not t.admin_locked:
        return False
    t.locked_at = t.verified_at = None
    db.commit()
    return True
