"""Read-only schedule views: a teacher's week, a class's (= its students') week, upcoming calendar days.
Used by the bot ("My schedule") and the web profile pages, so everyone sees the same data."""
import html
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ClassGroup, SessionSlot, Subject, Teacher, TimetableEntry
from . import sessions as ss

DAYS_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DAYS_KM = ["ច័ន្ទ", "អង្គារ", "ពុធ", "ព្រហស្បតិ៍", "សុក្រ", "សៅរ៍", "អាទិត្យ"]


def _week(db: Session, q) -> list[list[dict]]:
    """7 lists (Mon..Sun) of rows {first, last, slots, class, subject, teacher, room}; consecutive slots of the same
    class+subject+teacher are merged into one double period."""
    slots = {s.id: s for s in db.scalars(select(SessionSlot))}
    C = {c.id: c for c in db.scalars(select(ClassGroup))}
    S = {s.id: s for s in db.scalars(select(Subject))}
    T = {t.id: t for t in db.scalars(select(Teacher))}
    days: list[list[dict]] = [[] for _ in range(7)]
    entries = sorted(db.scalars(q), key=lambda e: (e.weekday, slots[e.slot_id].start))
    for e in entries:
        sl = slots[e.slot_id]
        rows = days[e.weekday]
        prev = rows[-1] if rows else None
        if (prev and prev["class_id"] == e.class_id and prev["subject_id"] == e.subject_id and prev["teacher_id"] == e.teacher_id
                and prev["last"].shift == sl.shift and prev["last"].number + 1 == sl.number):
            prev["last"] = sl
            prev["n"] += 1
            continue
        rows.append({"first": sl, "last": sl, "n": 1, "class_id": e.class_id, "subject_id": e.subject_id,
                     "teacher_id": e.teacher_id, "class": C.get(e.class_id), "subject": S.get(e.subject_id),
                     "teacher": T.get(e.teacher_id), "room": e.room or ""})
    for rows in days:
        for r in rows:
            f, l = r["first"], r["last"]
            r["time"] = f"{f.start:%H:%M}-{l.end:%H:%M}"
            r["label"] = f"{f.shift.title()} {f.number}" + (f"+{l.number}" if l.id != f.id else "")
    return days


def teacher_week(db: Session, teacher_id: int) -> list[list[dict]]:
    return _week(db, select(TimetableEntry).where(TimetableEntry.teacher_id == teacher_id))


def class_week(db: Session, class_id: int) -> list[list[dict]]:
    return _week(db, select(TimetableEntry).where(TimetableEntry.class_id == class_id))


def conflicts(db: Session) -> list[str]:
    """Problems that make schedules wrong: a teacher or a class booked twice in the same slot."""
    out = []
    slots = {s.id: s for s in db.scalars(select(SessionSlot))}
    T = {t.id: t for t in db.scalars(select(Teacher))}
    C = {c.id: c for c in db.scalars(select(ClassGroup))}
    J = {j.id: j.name.strip().lower() for j in db.scalars(select(Subject))}
    seen_t, seen_c = {}, {}
    for e in db.scalars(select(TimetableEntry).order_by(TimetableEntry.id)):
        when = f"{DAYS_EN[e.weekday]} {slots[e.slot_id].label}" if e.slot_id in slots else DAYS_EN[e.weekday]
        k = (e.weekday, e.slot_id, e.teacher_id)
        tag = (J.get(e.subject_id), e.room) if e.room else ("#", e.id)  # joint class: same subject + same room is fine
        if k in seen_t and seen_t[k][0] != e.class_id and seen_t[k][1] != tag:
            out.append(f"Teacher {T[e.teacher_id].name if e.teacher_id in T else e.teacher_id} has 2 classes on {when}")
        seen_t.setdefault(k, (e.class_id, tag))
        k = (e.weekday, e.slot_id, e.class_id)
        if k in seen_c:
            out.append(f"Class {C[e.class_id].name if e.class_id in C else e.class_id} has 2 sessions on {when}")
        seen_c.setdefault(k, e.id)
    return out


def upcoming(db: Session, faculty_id: int | None, today: date, days: int = 45) -> list:
    return [e for e in ss.calendar_events(db, today, today + timedelta(days=days), faculty_id) if e.kind != "semester"
            or e.start >= today]


def week_text(db: Session, days: list[list[dict]], lang: str, who: str, today: date, faculty_id: int | None,
              show_teacher: bool) -> str:
    """Telegram message for a weekly schedule + this week's no-class days + upcoming calendar events."""
    names = DAYS_KM if lang == "km" else DAYS_EN
    monday = today - timedelta(days=today.weekday())
    esc = html.escape
    lines = [f"🗓 <b>{esc(who)}</b>"]
    any_ = False
    for wd in range(7):
        rows = days[wd]
        if not rows:
            continue
        any_ = True
        d = monday + timedelta(days=wd)
        reason = ss.no_class_reason(db, d, faculty_id)
        mark = "👉 " if d == today else ""
        lines.append(f"\n{mark}<b>{names[wd]} {d:%d/%m}</b>" + (f"  🚫 {esc(reason)}" if reason else ""))
        for r in rows:
            other = (r["teacher"].name if r["teacher"] else "") if show_teacher else (r["class"].name if r["class"] else "")
            dbl = " ⏸2" if r["n"] > 1 else ""
            room = f" · 🏫 {esc(r['room'])}" if r["room"] else ""
            lines.append(f"  {r['time']} {esc(r['subject'].name if r['subject'] else '?')} · {esc(other)}{room}{dbl}")
    if not any_:
        lines.append("\n" + ("មិនទាន់មានកាលវិភាគទេ។ សូមទាក់ទងអ្នកគ្រប់គ្រង។" if lang == "km"
                             else "No timetable yet. Ask the admin to enter it."))
    evs = upcoming(db, faculty_id, today)
    if evs:
        lines.append("\n📆 " + ("ប្រតិទិនសិក្សា" if lang == "km" else "Academic calendar"))
        for e in evs[:8]:
            span = f"{e.start:%d/%m}" + (f"-{e.end:%d/%m}" if e.end != e.start else "")
            lines.append(f"  {span} {esc(e.name)}")
    if any(r["n"] > 1 for rows in days for r in rows):
        lines.append("\n⏸2 = " + ("ម៉ោងភ្ជាប់គ្នា ចុះវត្តមានតែម្តង" if lang == "km" else "double period, check in once"))
    return "\n".join(lines)
