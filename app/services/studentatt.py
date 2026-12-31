"""Student attendance per teaching session (teacher's own class only)."""
from collections import Counter
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..models import Student, StudentAttendance, TeacherAttendance, SessionSurvey, SessionSlot, Teacher, is_real_student
from . import sessions as ss, settings as cfgs

STATUSES = ["present", "absent", "late", "permission"]
EMOJI = {"present": "✅", "absent": "❌", "late": "🕒", "permission": "📝"}
SELF = "📍"  # marker: student checked in by QR/Telegram with verified location
ISSUES = ["none", "equipment", "room", "few_students", "other"]


class AttendanceError(Exception):
    pass


def is_locked(db: Session, ta: TeacherAttendance, now: datetime | None = None) -> bool:
    now = now or ss.now_local()
    _, en = ss.record_bounds(db, ta)
    return now > en + timedelta(hours=cfgs.get_rules(db).attendance_lock_hours)


def open_marks(db: Session, ta: TeacherAttendance, by: str, now: datetime | None = None) -> list[StudentAttendance]:
    """Create default (present) rows for every student of the class that has none yet; return all rows."""
    now = now or ss.now_local()
    default = "absent" if cfgs.get_rules(db).student_default_absent else "present"
    have = {m.student_id: m for m in db.scalars(select(StudentAttendance).where(StudentAttendance.ta_id == ta.id))}
    for st in db.scalars(select(Student).where(Student.class_id == ta.class_id, Student.status == "active",
                                               is_real_student()).order_by(Student.student_code)):
        if st.id not in have:
            m = StudentAttendance(ta_id=ta.id, student_id=st.id, day=ta.day, class_id=ta.class_id,
                                  status=default, updated_at=now, updated_by=by)
            db.add(m)
            have[st.id] = m
    db.commit()
    return list(db.scalars(select(StudentAttendance).join(Student, Student.id == StudentAttendance.student_id)
                           .where(StudentAttendance.ta_id == ta.id).order_by(Student.student_code)))


def _guard(db, teacher: Teacher | None, ta: TeacherAttendance, now):
    if teacher is not None and ta.teacher_id != teacher.id:
        raise AttendanceError("not_your_class")
    if teacher is not None and is_locked(db, ta, now):
        raise AttendanceError("locked")


def cycle_status(db: Session, teacher: Teacher | None, ta_id: int, student_id: int, now=None, by="") -> str:
    now = now or ss.now_local()
    ta = db.get(TeacherAttendance, ta_id)
    _guard(db, teacher, ta, now)
    m = db.scalar(select(StudentAttendance).where(StudentAttendance.ta_id == ta_id, StudentAttendance.student_id == student_id))
    if m is None:
        raise AttendanceError("no_student")
    m.status = STATUSES[(STATUSES.index(m.status) + 1) % len(STATUSES)]
    m.updated_at, m.updated_by = now, by or (teacher.teacher_code if teacher else "")
    db.commit()
    return m.status


def set_status(db: Session, teacher: Teacher | None, ta_id: int, student_id: int, status: str, now=None, by="", note=None):
    if status not in STATUSES:
        raise AttendanceError("bad_status")
    now = now or ss.now_local()
    ta = db.get(TeacherAttendance, ta_id)
    _guard(db, teacher, ta, now)
    m = db.scalar(select(StudentAttendance).where(StudentAttendance.ta_id == ta_id, StudentAttendance.student_id == student_id))
    if m is None:
        raise AttendanceError("no_student")
    m.status, m.updated_at, m.updated_by = status, now, by or (teacher.teacher_code if teacher else "")
    if note is not None:
        m.note = note
    db.commit()


def mark_all(db: Session, teacher: Teacher | None, ta_id: int, status: str = "present", now=None, by="") -> int:
    now = now or ss.now_local()
    ta = db.get(TeacherAttendance, ta_id)
    _guard(db, teacher, ta, now)
    n = 0
    for m in db.scalars(select(StudentAttendance).where(StudentAttendance.ta_id == ta_id)):
        m.status, m.updated_at, m.updated_by = status, now, by or (teacher.teacher_code if teacher else "")
        n += 1
    db.commit()
    return n


def summary(db: Session, ta_id: int) -> dict:
    c = Counter(m.status for m in db.scalars(select(StudentAttendance).where(StudentAttendance.ta_id == ta_id)))
    return {s: c.get(s, 0) for s in STATUSES} | {"total": sum(c.values())}


def submit(db: Session, teacher: Teacher | None, ta_id: int, issues: list[str] | None = None, remarks: str | None = None,
           now=None) -> SessionSurvey:
    now = now or ss.now_local()
    ta = db.get(TeacherAttendance, ta_id)
    _guard(db, teacher, ta, now)
    sv = db.scalar(select(SessionSurvey).where(SessionSurvey.ta_id == ta_id)) or SessionSurvey(ta_id=ta_id)
    db.add(sv)
    if issues is not None:
        sv.issues = ",".join(i for i in issues if i in ISSUES)
    if remarks is not None:
        sv.remarks = remarks
    sv.submitted_at = now
    db.commit()
    return sv


def student_percentages(db: Session, class_id: int) -> dict[int, tuple[int, int]]:
    """student_id -> (attended incl. late & permission-excused?, total). Present+late count as attended;
    permission is excused (excluded from total); absent counts against."""
    out: dict[int, list[int]] = {}
    for m in db.scalars(select(StudentAttendance).where(StudentAttendance.class_id == class_id)):
        a = out.setdefault(m.student_id, [0, 0])
        if m.status == "permission":
            continue
        a[1] += 1
        if m.status in ("present", "late"):
            a[0] += 1
    return {k: (v[0], v[1]) for k, v in out.items()}
