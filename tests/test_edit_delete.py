"""v3.3.2: edit + delete (with linked data, confirm page and automatic backup)."""
from datetime import datetime, date, timedelta
from sqlalchemy import select, func

from app.models import (Teacher, TeacherAttendance, SessionSlot, ClassGroup, Subject, Student, StudentAttendance,
                        TimetableEntry, LeaveRequest, Campus, AuditLog)
from app.services import attendance as att, studentatt as sa, leave as lv, backup
from tests.test_web import client  # noqa: F401  (fixture)


def _count(db, model, *where):
    return db.scalar(select(func.count()).select_from(model).where(*where))


def _session_with_students(db):
    """Teacher check-in with marks for 2 students; returns (teacher, class, record id)."""
    t = db.scalar(select(Teacher)); t.status = "approved"
    c = db.scalar(select(ClassGroup)); s = db.scalar(select(Subject))
    slot = db.scalar(select(SessionSlot).order_by(SessionSlot.start))
    db.add_all([Student(student_code="X1", name="Sok", class_id=c.id), Student(student_code="X2", name="Dara", class_id=c.id)])
    db.commit()
    now = datetime(2026, 12, 10, 7, 30)
    r = att.check_in(db, t, class_id=c.id, subject_id=s.id, slot_id=slot.id, lat=11.5564, lng=104.9282, now=now, sent_at=now)
    sa.open_marks(db, r.record, "test")
    db.commit()
    return t, c, r.record.id


def _no_backup(monkeypatch, made):
    monkeypatch.setattr(backup, "backup_now", lambda keep=30: made.append(1) or "ppi_test.zip")


def test_delete_teacher_needs_confirm_backs_up_and_removes_history(client, monkeypatch):
    made = []
    _no_backup(monkeypatch, made)
    with client.S() as db:
        t, c, rid = _session_with_students(db)
        tid = t.id
        lv.create(db, t, "sick", date.today() + timedelta(days=2))
        assert _count(db, StudentAttendance, StudentAttendance.ta_id == rid) >= 2
    page = client.get(f"/delete/teacher/{tid}").text
    assert "teaching sessions" in page and "timetable entries" in page and "leave requests" in page
    client.post(f"/delete/teacher/{tid}", data={})  # box not ticked -> nothing happens
    with client.S() as db:
        assert db.get(Teacher, tid) and not made
    r = client.post(f"/delete/teacher/{tid}", data={"sure": "1"})
    assert r.status_code == 303 and r.headers["location"] == "/teachers"
    with client.S() as db:
        assert db.get(Teacher, tid) is None and made == [1]
        assert _count(db, TeacherAttendance, TeacherAttendance.teacher_id == tid) == 0
        assert _count(db, StudentAttendance, StudentAttendance.ta_id == rid) == 0
        assert _count(db, TimetableEntry, TimetableEntry.teacher_id == tid) == 0
        assert _count(db, LeaveRequest, LeaveRequest.teacher_id == tid) == 0
        log = db.scalar(select(AuditLog).where(AuditLog.action == "delete", AuditLog.entity == "teacher"))
        assert "backup ppi_test.zip" in log.detail
    for p in ["/", "/teachers", "/attendance?day=2026-12-10", "/student-attendance?day=2026-12-10", "/timetable", "/leave?status=all"]:
        assert client.get(p).status_code == 200, p


def test_delete_class_removes_students_and_sessions(client, monkeypatch):
    _no_backup(monkeypatch, [])
    with client.S() as db:
        t, c, rid = _session_with_students(db)
        cid = c.id
    assert "students" in client.get(f"/delete/class/{cid}").text
    client.post(f"/delete/class/{cid}", data={"sure": "1"})
    with client.S() as db:
        assert db.get(ClassGroup, cid) is None
        assert _count(db, Student, Student.class_id == cid) == 0
        assert db.get(TeacherAttendance, rid) is None
        assert _count(db, TimetableEntry, TimetableEntry.class_id == cid) == 0
    assert client.get("/classes").status_code == 200 and client.get("/timetable").status_code == 200


def test_delete_subject_student_attendance_leave(client, monkeypatch):
    _no_backup(monkeypatch, [])
    with client.S() as db:
        t, c, rid = _session_with_students(db)
        sj = db.get(TeacherAttendance, rid).subject_id
        st = db.scalar(select(Student).where(Student.student_code == "X1")).id
        lid = lv.create(db, t, "sick", date.today() + timedelta(days=3)).id
    client.post(f"/delete/student/{st}", data={"sure": "1"})
    client.post(f"/delete/leave/{lid}", data={"sure": "1"})
    client.post(f"/delete/attendance/{rid}", data={"sure": "1"})
    client.post(f"/delete/subject/{sj}", data={"sure": "1"})
    with client.S() as db:
        assert db.get(Student, st) is None and db.get(LeaveRequest, lid) is None
        assert db.get(TeacherAttendance, rid) is None and db.get(Subject, sj) is None
        assert _count(db, StudentAttendance, StudentAttendance.ta_id == rid) == 0


def test_last_campus_cannot_be_deleted_and_backup_failure_stops_delete(client, monkeypatch):
    with client.S() as db:
        cid = db.scalar(select(Campus)).id
        tid = db.scalar(select(Teacher)).id
    _no_backup(monkeypatch, [])
    assert "only campus" in client.get(f"/delete/campus/{cid}").text
    client.post(f"/delete/campus/{cid}", data={"sure": "1"})
    with client.S() as db:
        assert db.get(Campus, cid)

    def boom(keep=30):
        raise OSError("disk full")
    monkeypatch.setattr(backup, "backup_now", boom)
    client.post(f"/delete/teacher/{tid}", data={"sure": "1"})
    with client.S() as db:
        assert db.get(Teacher, tid)  # not deleted without a backup
    assert client.get("/delete/nonsense/1").status_code == 303


def test_edit_student_teacher_class_leave(client):
    with client.S() as db:
        c1, c2 = db.scalars(select(ClassGroup).limit(2)).all()
        db.add_all([Student(student_code="E1", name="Old", class_id=c1.id), Student(student_code="E2", name="Other", class_id=c1.id)])
        db.commit()
        s1 = db.scalar(select(Student).where(Student.student_code == "E1")).id
        t1, t2 = db.scalars(select(Teacher).limit(2)).all()
        lid = lv.create(db, t1, "sick", date.today() + timedelta(days=5)).id
        t1id, t2code, fac = t1.id, t2.teacher_code, t1.faculty_id
        c1id, c2id = c1.id, c2.id
    assert client.get(f"/students/{s1}").status_code == 200
    client.post(f"/students/{s1}", data=dict(student_code="E2", name="New", class_id=c2id))  # duplicate ID rejected
    client.post(f"/students/{s1}", data=dict(student_code="E9", name="New name", phone="099", class_id=c2id))
    with client.S() as db:
        s = db.get(Student, s1)
        assert (s.student_code, s.name, s.phone, s.class_id) == ("E9", "New name", "099", c2id)
    client.post(f"/teachers/{t1id}", data=dict(teacher_code=t2code, name="X", faculty_id=fac))  # duplicate ID rejected
    client.post(f"/teachers/{t1id}", data=dict(teacher_code="T-NEW", name="Renamed", faculty_id=fac))
    with client.S() as db:
        t = db.get(Teacher, t1id)
        assert (t.teacher_code, t.name) == ("T-NEW", "Renamed")
    client.post(f"/classes/{c1id}/update", data=dict(name="Group Z", year=2, shift="evening", faculty_id=fac))
    with client.S() as db:
        c = db.get(ClassGroup, c1id)
        assert (c.name, c.year, c.shift) == ("Group Z", 2, "evening")
    assert client.get(f"/leave/{lid}/edit").status_code == 200
    d = date.today() + timedelta(days=6)
    client.post(f"/leave/{lid}/edit", data=dict(kind="mission", date_from=str(d), date_to=str(d - timedelta(days=1)), status="approved"))
    with client.S() as db:
        assert db.get(LeaveRequest, lid).kind == "sick"  # end before start rejected
    client.post(f"/leave/{lid}/edit", data=dict(kind="mission", date_from=str(d), date_to=str(d + timedelta(days=1)),
                                                status="approved", reason="workshop", comment="ok"))
    with client.S() as db:
        l = db.get(LeaveRequest, lid)
        assert (l.kind, l.date_from, l.status, l.reason) == ("mission", d, "approved", "workshop") and l.decided_by == "web:admin"
    for p in ["/classes", f"/classes/{c1id}", "/leave?status=all", "/subjects", "/attendance", f"/teachers/{t1id}", "/settings"]:
        assert client.get(p).status_code == 200, p
