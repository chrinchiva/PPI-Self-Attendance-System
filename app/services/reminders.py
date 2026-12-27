"""Automatic Telegram reminders. Pure logic: caller supplies the send function.

Per scheduled session (kind, once per teacher/day/slot):
  before     N min before start (remind_before_min)
  start      at the start time: "your class starts now" (still on time)
  missing    late_after_min after start without check-in (teacher + head/admin)
  last_call  5 min before check-in closes (max_late_min)
  missed     check-in closed (max_late_min passed): teacher + head/admin
  end        session (or double period) ended: check-out + student attendance
"""
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from ..models import Teacher, TimetableEntry, SessionSlot, ReminderLog, ClassGroup, Subject, SessionSurvey
from . import sessions as ss, settings as cfgs, leave, testmode

LAST_CALL_MIN = 5


def _once(db: Session, teacher_id, day, slot_id, kind) -> bool:
    """Record reminder; False if it was already sent."""
    db.add(ReminderLog(teacher_id=teacher_id, day=day, slot_id=slot_id, kind=kind))
    try:
        db.commit()
        return True
    except IntegrityError:
        db.rollback()
        return False


def supervisors(db: Session, t: Teacher) -> list[Teacher]:
    """Faculty head(s) of the teacher + all admins that joined the bot (never the teacher themself)."""
    rows = db.scalars(select(Teacher).where(Teacher.telegram_id.is_not(None), Teacher.status == "approved",
                                            Teacher.role.in_(["head", "admin", "superadmin"]))).all()
    return [h for h in rows if h.id != t.id and (h.role != "head" or h.faculty_id == t.faculty_id)]


def due_messages(db: Session, now: datetime | None = None) -> list[dict]:
    """Return [{tg_id, text, kind, teacher_id, slot_id, ta_id?}] not yet sent. Marks them as sent."""
    now = now or ss.now_local()
    today = now.date()
    rules = cfgs.get_rules(db)
    if not rules.reminders_enabled or ss.is_holiday(db, today):
        return []
    out: list[dict] = []
    on_leave = leave.on_leave_ids(db, today)
    slots = {s.id: s for s in db.scalars(select(SessionSlot))}
    recs_cache: dict[int, dict] = {}
    testing = testmode.active(db, now)  # while the admin is testing: no late / missed warnings or alerts

    def boss(t, kind, slot_id, text):
        if rules.notify_head:
            for h in supervisors(db, t):
                out.append(dict(tg_id=h.telegram_id, kind=kind, teacher_id=t.id, slot_id=slot_id, text=text))

    for e in db.scalars(select(TimetableEntry).where(TimetableEntry.weekday == today.weekday())):
        t = db.get(Teacher, e.teacher_id)
        if not t or t.status != "approved" or not t.telegram_id or e.teacher_id in on_leave:
            continue
        if ss.is_holiday(db, today, t.faculty_id):  # faculty-specific exam week / break
            continue
        slot = slots[e.slot_id]
        st, en = ss.slot_bounds(slot, today)
        cls, sub = db.get(ClassGroup, e.class_id), db.get(Subject, e.subject_id)
        label = f"{slot.label} · {cls.name if cls else '?'} · {sub.name if sub else '?'}"
        if t.id not in recs_cache:
            recs_cache[t.id] = ss.records_by_slot(db, t.id, today)
        rec = recs_cache[t.id].get(slot.id)  # a double period covers the 2nd slot too
        close_at = st + timedelta(minutes=rules.max_late_min) if rules.max_late_min else None
        if not rec:
            # 1) before start
            if t.notify and st - timedelta(minutes=rules.remind_before_min) <= now < st:
                if _once(db, t.id, today, slot.id, "before"):
                    mins = max(int((st - now).total_seconds() // 60), 0)
                    out.append(dict(tg_id=t.telegram_id, kind="before", teacher_id=t.id, slot_id=slot.id,
                                    text=f"⏰ {label}\nStarts in {mins} min. / ចាប់ផ្តើមក្នុង {mins} នាទី។"))
            # 2) starts now - still on time
            if t.notify and st <= now < st + timedelta(minutes=max(1, min(rules.late_after_min, 5))):
                if _once(db, t.id, today, slot.id, "start"):
                    out.append(dict(tg_id=t.telegram_id, kind="before", teacher_id=t.id, slot_id=slot.id,
                                    text=f"🔔 {label}\nYour class starts NOW - check in to be on time "
                                         f"(late after {st + timedelta(minutes=rules.late_after_min):%H:%M}).\n"
                                         f"ថ្នាក់ចាប់ផ្តើមឥឡូវនេះ - សូមចុះវត្តមាន។"))
            if testing:
                continue
            # 3) late, not checked in
            if st + timedelta(minutes=rules.late_after_min) <= now < (close_at or en) and now < en:
                if _once(db, t.id, today, slot.id, "missing"):
                    if t.notify:
                        extra = f"\nCheck-in closes at {close_at:%H:%M}. / បិទការចុះវត្តមាននៅម៉ោង {close_at:%H:%M}។" if close_at else ""
                        out.append(dict(tg_id=t.telegram_id, kind="missing", teacher_id=t.id, slot_id=slot.id,
                                        text=f"⚠️ {label}\nYou are late - not checked in yet. / អ្នកយឺត មិនទាន់ចុះវត្តមាន។{extra}"))
                    boss(t, "head_missing", slot.id, f"🔴 {t.name} has not checked in (late): {label}")
            # 4) last call before check-in closes
            if close_at and close_at - timedelta(minutes=LAST_CALL_MIN) <= now < close_at and now < en and t.notify:
                if _once(db, t.id, today, slot.id, "last_call"):
                    out.append(dict(tg_id=t.telegram_id, kind="missing", teacher_id=t.id, slot_id=slot.id,
                                    text=f"⛔ {label}\nCheck-in closes at {close_at:%H:%M} ({rules.max_late_min} min after start). "
                                         f"After that the session counts as missed.\n"
                                         f"ការចុះវត្តមានបិទនៅម៉ោង {close_at:%H:%M}។"))
            # 5) check-in closed -> missed
            if close_at and close_at <= now < en + timedelta(minutes=60):
                if _once(db, t.id, today, slot.id, "missed"):
                    if t.notify:
                        out.append(dict(tg_id=t.telegram_id, kind="missed", teacher_id=t.id, slot_id=slot.id,
                                        text=f"❌ {label}\nMore than {rules.max_late_min} min late: this session is recorded as "
                                             f"MISSED. Contact your head/admin if you taught it.\n"
                                             f"យឺតលើស {rules.max_late_min} នាទី៖ ម៉ោងនេះត្រូវបានកត់ថាអវត្តមាន។"))
                    boss(t, "head_missed", slot.id,
                         f"⛔ {t.name} ({t.teacher_code}) did not check in within {rules.max_late_min} min - session missed: {label}")
            continue
        # 6) end of the session / double period: check-out + student attendance (once, on the record's first slot)
        if rec.slot_id != slot.id:
            continue
        _, rec_end = ss.record_bounds(db, rec)
        if now >= rec_end and (rec.status == "open" or not db.scalar(select(SessionSurvey).where(
                SessionSurvey.ta_id == rec.id, SessionSurvey.submitted_at.is_not(None)))):
            if t.notify and _once(db, t.id, today, slot.id, "end"):
                todo = []
                if rec.status == "open":
                    todo.append("⏹ End Teaching / បញ្ចប់ការបង្រៀន")
                todo.append("👥 Submit student attendance / បញ្ជូនវត្តមានសិស្ស")
                out.append(dict(tg_id=t.telegram_id, kind="end", teacher_id=t.id, slot_id=slot.id, ta_id=rec.id,
                                text=f"🔔 {ss.slot_text(db, rec)} · {cls.name if cls else ''}\nSession ended:\n" + "\n".join(todo)))
    return out
