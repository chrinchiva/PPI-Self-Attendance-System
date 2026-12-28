"""Delete a record together with everything that points to it.

impact() counts what would go (shown on the confirm page); delete() removes it. The web layer makes a backup first."""
from sqlalchemy import select, update, delete as sql_delete, func
from sqlalchemy.orm import Session

from . import info_change, profiles

from ..models import (Teacher, ClassGroup, Student, Subject, Campus, Faculty, TimetableEntry, TeacherAttendance,
                      StudentAttendance, SessionSurvey, LeaveRequest, ReminderLog)

KINDS = ("teacher", "class", "student", "subject", "leave", "attendance", "campus")
MODEL = {"teacher": Teacher, "class": ClassGroup, "student": Student, "subject": Subject, "leave": LeaveRequest,
         "attendance": TeacherAttendance, "campus": Campus}


def _count(db: Session, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


def _ta_ids(db: Session, *where) -> list[int]:
    return list(db.scalars(select(TeacherAttendance.id).where(*where)))


def label(db: Session, kind: str, obj) -> str:
    if kind == "teacher":
        return f"teacher {obj.teacher_code} · {obj.name}"
    if kind == "class":
        return f"class {obj.faculty.name_en} · Year {obj.year} · {obj.name}"
    if kind == "student":
        return f"student {obj.student_code} · {obj.name}"
    if kind == "subject":
        return f"subject {obj.name}"
    if kind == "leave":
        t = db.get(Teacher, obj.teacher_id)
        return f"leave request of {t.name if t else '?'} ({obj.date_from} → {obj.date_to})"
    if kind == "attendance":
        t = db.get(Teacher, obj.teacher_id)
        return f"attendance record of {t.name if t else '?'} on {obj.day}"
    if kind == "campus":
        return f"campus {obj.name}"
    return kind


def impact(db: Session, kind: str, oid: int) -> dict[str, int]:
    """Linked records that will be deleted too (only non-zero counts)."""
    out: dict[str, int] = {}
    if kind == "teacher":
        ta = _ta_ids(db, TeacherAttendance.teacher_id == oid)
        out = {"teaching sessions (check-ins)": len(ta),
               "student attendance marks": _count(db, StudentAttendance, StudentAttendance.ta_id.in_(ta)) if ta else 0,
               "timetable entries": _count(db, TimetableEntry, TimetableEntry.teacher_id == oid),
               "leave requests": _count(db, LeaveRequest, LeaveRequest.teacher_id == oid)}
    elif kind == "class":
        ta = _ta_ids(db, TeacherAttendance.class_id == oid)
        out = {"students": _count(db, Student, Student.class_id == oid),
               "teaching sessions (check-ins)": len(ta),
               "student attendance marks": _count(db, StudentAttendance, StudentAttendance.class_id == oid),
               "timetable entries": _count(db, TimetableEntry, TimetableEntry.class_id == oid)}
    elif kind == "student":
        out = {"attendance marks": _count(db, StudentAttendance, StudentAttendance.student_id == oid)}
    elif kind == "subject":
        ta = _ta_ids(db, TeacherAttendance.subject_id == oid)
        out = {"teaching sessions (check-ins)": len(ta),
               "student attendance marks": _count(db, StudentAttendance, StudentAttendance.ta_id.in_(ta)) if ta else 0,
               "timetable entries": _count(db, TimetableEntry, TimetableEntry.subject_id == oid)}
    elif kind == "attendance":
        out = {"student attendance marks": _count(db, StudentAttendance, StudentAttendance.ta_id == oid)}
    return {k: v for k, v in out.items() if v}


def blocked(db: Session, kind: str, oid: int) -> str | None:
    """Reason a delete is not allowed, or None."""
    if kind == "campus" and _count(db, Campus) <= 1:
        return "This is the only campus. Add another campus first (check-ins need at least one)."
    return None


def _drop_sessions(db: Session, ta_ids: list[int]) -> None:
    if not ta_ids:
        return
    db.execute(sql_delete(StudentAttendance).where(StudentAttendance.ta_id.in_(ta_ids)))
    db.execute(sql_delete(SessionSurvey).where(SessionSurvey.ta_id.in_(ta_ids)))
    db.execute(sql_delete(TeacherAttendance).where(TeacherAttendance.id.in_(ta_ids)))


def delete(db: Session, kind: str, oid: int) -> None:
    """Delete the record and its dependants. Caller commits."""
    obj = db.get(MODEL[kind], oid)
    if obj is None:
        return
    if kind in ("teacher", "student"):  # profile photo file
        o = db.get(MODEL[kind], oid)
        if o is not None:
            profiles.delete_photo(o.photo)
        info_change.purge_people(db, kind, [oid])
    if kind == "teacher":
        _drop_sessions(db, _ta_ids(db, TeacherAttendance.teacher_id == oid))
        db.execute(sql_delete(TimetableEntry).where(TimetableEntry.teacher_id == oid))
        db.execute(sql_delete(LeaveRequest).where(LeaveRequest.teacher_id == oid))
        db.execute(update(LeaveRequest).where(LeaveRequest.substitute_id == oid).values(substitute_id=None))
        db.execute(sql_delete(ReminderLog).where(ReminderLog.teacher_id == oid))
        db.execute(update(Faculty).where(Faculty.head_teacher_id == oid).values(head_teacher_id=None))
    elif kind == "class":
        _drop_sessions(db, _ta_ids(db, TeacherAttendance.class_id == oid))
        sids = list(db.scalars(select(Student.id).where(Student.class_id == oid)))
        for ph in db.scalars(select(Student.photo).where(Student.class_id == oid, Student.photo.is_not(None))):
            profiles.delete_photo(ph)
        db.execute(sql_delete(StudentAttendance).where(StudentAttendance.class_id == oid))
        if sids:
            info_change.purge_people(db, "student", sids)
            db.execute(sql_delete(StudentAttendance).where(StudentAttendance.student_id.in_(sids)))
        db.execute(sql_delete(Student).where(Student.class_id == oid))
        db.execute(sql_delete(TimetableEntry).where(TimetableEntry.class_id == oid))
    elif kind == "student":
        db.execute(sql_delete(StudentAttendance).where(StudentAttendance.student_id == oid))
    elif kind == "subject":
        _drop_sessions(db, _ta_ids(db, TeacherAttendance.subject_id == oid))
        db.execute(sql_delete(TimetableEntry).where(TimetableEntry.subject_id == oid))
    elif kind == "attendance":
        _drop_sessions(db, [oid])
        db.expire_all()
        return
    db.expire_all()
    obj = db.get(MODEL[kind], oid)
    if obj is not None:
        db.delete(obj)
