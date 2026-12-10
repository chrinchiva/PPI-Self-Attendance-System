"""Automatic Telegram reminders (before / missing / end). Pure logic: caller supplies the send function."""
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from ..models import Teacher, TimetableEntry, SessionSlot, TeacherAttendance, ReminderLog, ClassGroup, Subject, SessionSurvey
from . import sessions as ss, settings as cfgs, leave


def _once(db: Session, teacher_id, day, slot_id, kind) -> bool:
    """Record reminder; False if it was already sent."""
    db.add(ReminderLog(teacher_id=teacher_id, day=day, slot_id=slot_id, kind=kind))
    try:
        db.commit()
        return True
    except IntegrityError:
        db.rollback()
        return False


def due_messages(db: Session, now: datetime | None = None) -> list[dict]:
    """Return [{tg_id, text, kind, teacher_id, slot_id, ta_id?}] not yet sent. Marks them as sent."""
    now = now or ss.now_local()
    rules = cfgs.get_rules(db)
    if not rules.reminders_enabled or ss.is_holiday(db, now.date()):
        return []
    out: list[dict] = []
    on_leave = leave.on_leave_ids(db, now.date())
    heads = {}
    for h in db.scalars(select(Teacher).where(Teacher.role.in_(["head", "admin", "superadmin"]), Teacher.telegram_id.is_not(None))):
        heads.setdefault(h.faculty_id, []).append(h)
    admins = [h for h in db.scalars(select(Teacher).where(Teacher.role.in_(["admin", "superadmin"]), Teacher.telegram_id.is_not(None)))]
    slots = {s.id: s for s in db.scalars(select(SessionSlot))}
    for e in db.scalars(select(TimetableEntry).where(TimetableEntry.weekday == now.weekday())):
        t = db.get(Teacher, e.teacher_id)
        if not t or t.status != "approved" or not t.telegram_id or e.teacher_id in on_leave:
            continue
        slot = slots[e.slot_id]
        st, en = ss.slot_bounds(slot, now.date())
        cls, sub = db.get(ClassGroup, e.class_id), db.get(Subject, e.subject_id)
        label = f"{slot.label} · {cls.name} · {sub.name}"
        rec = db.scalar(select(TeacherAttendance).where(
            TeacherAttendance.teacher_id == t.id, TeacherAttendance.day == now.date(), TeacherAttendance.slot_id == slot.id))
        # 1) before start
        if t.notify and not rec and st - timedelta(minutes=rules.remind_before_min) <= now < st:
            if _once(db, t.id, now.date(), slot.id, "before"):
                mins = max(int((st - now).total_seconds() // 60), 0)
                out.append(dict(tg_id=t.telegram_id, kind="before", teacher_id=t.id, slot_id=slot.id,
                                text=f"⏰ {label}\nStarts in {mins} min. / ចាប់ផ្តើមក្នុង {mins} នាទី។"))
        # 2) missing check-in
        if not rec and st + timedelta(minutes=rules.late_after_min) <= now < en:
            if _once(db, t.id, now.date(), slot.id, "missing"):
                if t.notify:
                    out.append(dict(tg_id=t.telegram_id, kind="missing", teacher_id=t.id, slot_id=slot.id,
                                    text=f"⚠️ {label}\nNot checked in yet. / មិនទាន់ចុះវត្តមាន។"))
                if rules.notify_head:
                    seen = set()
                    for h in heads.get(t.faculty_id, []) + admins:
                        if h.id not in seen and h.id != t.id:
                            seen.add(h.id)
                            out.append(dict(tg_id=h.telegram_id, kind="head_missing", teacher_id=t.id, slot_id=slot.id,
                                            text=f"🔴 {t.name} has not checked in: {label}"))
        # 3) end of session: check-out + student attendance
        if rec and now >= en and (rec.status == "open" or not db.scalar(select(SessionSurvey).where(
                SessionSurvey.ta_id == rec.id, SessionSurvey.submitted_at.is_not(None)))):
            if t.notify and _once(db, t.id, now.date(), slot.id, "end"):
                todo = []
                if rec.status == "open":
                    todo.append("⏹ End Teaching / បញ្ចប់ការបង្រៀន")
                todo.append("👥 Submit student attendance / បញ្ជូនវត្តមានសិស្ស")
                out.append(dict(tg_id=t.telegram_id, kind="end", teacher_id=t.id, slot_id=slot.id, ta_id=rec.id,
                                text=f"🔔 {label}\nSession ended:\n" + "\n".join(todo)))
    return out
