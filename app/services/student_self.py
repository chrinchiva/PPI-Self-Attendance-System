"""Student side: link Telegram via QR card, own attendance, location-verified self check-in."""
import secrets
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..models import Student, StudentAttendance, TeacherAttendance, Campus, SessionSlot, Teacher, ClassGroup
from . import geo, sessions as ss, settings as cfgs, studentatt as sa, testmode
from .attendance import Result, _validate_location

PREFIX = "s_"  # Telegram start payload prefix for students (teachers use the bare token)


def new_token() -> str:
    return secrets.token_urlsafe(9)


def qr_url(bot_username: str, student: Student) -> str | None:
    if not bot_username or not student.invite_token:
        return None
    return f"https://t.me/{bot_username}?start={PREFIX}{student.invite_token}"


def telegram_in_use(db: Session, tg_id: int) -> bool:
    return bool(db.scalar(select(Student).where(Student.telegram_id == tg_id))
                or db.scalar(select(Teacher).where(Teacher.telegram_id == tg_id)))


def link(db: Session, payload: str, tg_id: int) -> tuple[str, Student | None]:
    """payload = token without prefix. Returns (code, student). Token is single-use: the QR card dies after linking."""
    if not payload:
        return "invite_bad", None
    st = db.scalar(select(Student).where(Student.invite_token == payload))
    if not st:
        return "invite_bad", None
    if st.status != "active":
        return "stu_left", None
    if telegram_in_use(db, tg_id):
        return "invite_taken", None
    st.telegram_id, st.invite_token = tg_id, None
    db.commit()
    return "stu_ok", st


def reset_qr(db: Session, st: Student) -> None:
    """Admin: unlink the phone and issue a fresh QR (lost phone / wrong person scanned)."""
    st.telegram_id, st.invite_token = None, new_token()
    db.commit()


def open_session_for(db: Session, st: Student, now: datetime | None = None) -> TeacherAttendance | None:
    """The teacher's currently OPEN session for the student's class (students cannot check in before the teacher starts)."""
    now = now or ss.now_local()
    return db.scalar(select(TeacherAttendance).where(
        TeacherAttendance.class_id == st.class_id, TeacherAttendance.day == now.date(),
        TeacherAttendance.status == "open").order_by(TeacherAttendance.start_time.desc()))


def check_in(db: Session, st: Student, *, lat: float, lng: float, accuracy: float | None = None,
             sent_at: datetime | None = None, forwarded: bool = False, now: datetime | None = None) -> Result:
    now = now or ss.now_local()
    if st.status != "active":
        return Result(False, "stu_left")
    rules = cfgs.get_rules(db)
    reject, flags = _validate_location(lat, lng, accuracy, sent_at, forwarded, now, rules)
    if reject:
        return Result(False, reject)
    ta = open_session_for(db, st, now)
    if ta is None:
        return Result(False, "no_session")
    g = geo.check_geofence(lat, lng, list(db.scalars(select(Campus))))
    if not g.inside and not (testmode.is_test(ta) and testmode.anywhere(db, now)):
        return Result(False, "outside", distance_m=g.distance_m, radius_m=g.radius_m)
    m = db.scalar(select(StudentAttendance).where(StudentAttendance.ta_id == ta.id, StudentAttendance.student_id == st.id))
    if m is not None and m.status == "permission":
        return Result(False, "permission")
    if m is not None and m.method == "self" and m.status in ("present", "late"):
        return Result(False, "already", record=ta)
    late = now > ta.start_time + timedelta(minutes=rules.late_after_min)
    status = "late" if late else "present"
    if m is None:
        m = StudentAttendance(ta_id=ta.id, student_id=st.id, day=ta.day, class_id=ta.class_id)
        db.add(m)
    m.status, m.method, m.lat, m.lng, m.distance_m, m.checked_at = status, "self", lat, lng, g.distance_m, now
    m.updated_at, m.updated_by = now, f"student:{st.student_code}"
    m.note = ("low GPS accuracy" if "low_accuracy" in flags else m.note)
    db.commit()
    return Result(True, "student_in", record=ta, distance_m=g.distance_m, flags=flags, extra={"status": status})


def my_attendance(db: Session, st: Student, limit: int = 8) -> dict:
    marks = db.scalars(select(StudentAttendance).where(StudentAttendance.student_id == st.id)
                       .order_by(StudentAttendance.day.desc(), StudentAttendance.id.desc())).all()
    counts = {k: 0 for k in sa.STATUSES}
    for m in marks:
        counts[m.status] = counts.get(m.status, 0) + 1
    counted = counts["present"] + counts["late"] + counts["absent"]  # permission is excused
    rate = round(100 * (counts["present"] + counts["late"]) / counted) if counted else None
    recent = []
    for m in marks[:limit]:
        ta = db.get(TeacherAttendance, m.ta_id)
        slot = db.get(SessionSlot, ta.slot_id) if ta else None
        recent.append({"day": m.day, "slot": slot.label if slot else "", "status": m.status, "self": m.method == "self"})
    return {"counts": counts, "rate": rate, "recent": recent, "total": len(marks)}
