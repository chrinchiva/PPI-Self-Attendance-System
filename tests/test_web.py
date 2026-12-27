import io
import pytest
from datetime import datetime
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from app.db import make_engine, Base
from app.web import main as web
from app.models import Teacher, TeacherAttendance, SessionSlot, ClassGroup, Subject
from app.services import attendance as att


@pytest.fixture()
def client(tmp_path, monkeypatch):
    eng = make_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, expire_on_commit=False)
    monkeypatch.setattr(web, "SessionLocal", S)
    with TestClient(web.app, follow_redirects=False) as c:
        r = c.post("/login", data={"username": "admin", "password": "ChangeMe123"})
        assert r.status_code == 303
        with S() as db:  # the first-use guide would redirect "/" (tested in test_v34.py)
            from app.services import setup_guide
            setup_guide.finish(db)
        c.S = S
        yield c


def test_requires_login(tmp_path):
    with TestClient(web.app, follow_redirects=False) as c:
        assert c.get("/teachers").headers["location"] == "/login"


def test_all_pages_render(client):
    for p in ["/", "/live/dashboard", "/teachers", "/teachers/1", "/classes", "/classes/1", "/subjects", "/timetable",
              "/attendance", "/student-attendance", "/leave", "/map", "/settings", "/audit", "/login",
              "/static/app.css", "/static/app.js", "/static/vendor/leaflet/leaflet.js"]:
        r = client.get(p)
        assert r.status_code == 200, p


def test_wrong_password(tmp_path):
    with TestClient(web.app, follow_redirects=False) as c:
        c.post("/login", data={"username": "admin", "password": "bad"})
        assert c.get("/").status_code == 303


def test_approve_teacher(client):
    with client.S() as db:
        t = db.scalar(select(Teacher)); t.status = "pending"; db.commit(); tid = t.id
    assert client.post(f"/teachers/{tid}/status", data={"action": "approve"}).status_code == 303
    with client.S() as db:
        assert db.get(Teacher, tid).status == "approved"


def test_timetable_conflict_detected(client):
    with client.S() as db:
        slot = db.scalar(select(SessionSlot)); c = db.scalar(select(ClassGroup)); s = db.scalar(select(Subject))
        t = db.scalar(select(Teacher))
    # seed already has Mon slot1 for this teacher/class -> must be rejected
    client.post("/timetable/add", data=dict(class_id=c.id, weekday=0, slot_id=slot.id, subject_id=s.id, teacher_id=t.id))
    with client.S() as db:
        from app.models import TimetableEntry
        n = len(db.scalars(select(TimetableEntry).where(TimetableEntry.weekday == 0, TimetableEntry.slot_id == slot.id,
                                                       TimetableEntry.teacher_id == t.id)).all())
    assert n == 1


def test_edit_attendance_requires_reason_and_recalcs(client):
    with client.S() as db:
        t = db.scalar(select(Teacher)); t.status = "approved"; db.commit()
        slot = db.scalar(select(SessionSlot).order_by(SessionSlot.start)); c = db.scalar(select(ClassGroup)); s = db.scalar(select(Subject))
        now = datetime(2026, 12, 10, 7, 30)
        r = att.check_in(db, t, class_id=c.id, subject_id=s.id, slot_id=slot.id, lat=11.5564, lng=104.9282,
                         now=now, sent_at=now)
        rid = r.record.id
    client.post(f"/attendance/{rid}", data=dict(start_time="2026-12-10T07:02", end_time="2026-12-10T08:30", reason=" "))
    with client.S() as db:
        assert db.get(TeacherAttendance, rid).is_late  # unchanged: blank reason rejected
    client.post(f"/attendance/{rid}", data=dict(start_time="2026-12-10T07:02", end_time="2026-12-10T08:30",
                                                reason="forgot to check in"))
    with client.S() as db:
        r = db.get(TeacherAttendance, rid)
        assert not r.is_late and r.duration_min == 88 and r.status == "closed"


def test_student_excel_import(client):
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active
    ws.append(["id", "name", "phone"]); ws.append(["S1", "Sok", "012"]); ws.append(["S2", "Dara", None])
    buf = io.BytesIO(); wb.save(buf)
    r = client.post("/classes/1/students/import", files={"file": ("s.xlsx", buf.getvalue())})
    assert r.status_code == 303
    assert "S2" in client.get("/classes/1").text


def test_new_features_web(client):
    from datetime import date, timedelta
    from app.models import LeaveRequest, Student
    # invite link + export
    with client.S() as db:
        from app.services import settings as cfgs
        cfgs.set_text(db, "bot_username", "ppi_test_bot")
        t = db.scalar(select(Teacher)); tid = t.id
    client.post(f"/teachers/{tid}/status", data={"action": "invite"})
    r = client.get("/teachers/invites.xlsx")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert "t.me/ppi_test_bot?start=" in client.get("/teachers").text
    # schedule template/export/import round trip through HTTP
    assert client.get("/timetable/template.xlsx").content[:2] == b"PK"
    data = client.get("/timetable/export.xlsx").content
    r = client.post("/timetable/import", files={"file": ("s.xlsx", data)}, data={})
    assert r.status_code == 200 and "Imported" in r.text
    r = client.post("/timetable/import", files={"file": ("bad.xlsx", b"not excel")}, data={})
    assert r.status_code == 200 and "Nothing imported" in r.text  # friendly error, no crash
    # rules + campus
    client.post("/settings/rules", data={"late_after_min": "20", "reminders_enabled": "1"})
    with client.S() as db:
        from app.services import settings as cfgs
        assert cfgs.get_rules(db).late_after_min == 20
    client.post("/settings/campus/save", data=dict(campus_id="new", name="B", lat="11.6", lng="104.9", radius_m="200", active="1"))
    r = client.post("/settings/campus/save", data=dict(campus_id="new", name="Bad", lat="999", lng="104.9", radius_m="200", active="1"))
    with client.S() as db:
        from app.models import Campus
        assert [c.name for c in db.scalars(select(Campus))] == ["PPI Main Campus", "B"]
    # leave decide
    with client.S() as db:
        t = db.scalar(select(Teacher)); 
        from app.services import leave
        lr = leave.create(db, t, "sick", date.today() + timedelta(days=1)); lid = lr.id
    assert client.post(f"/leave/{lid}/decide", data={"decision": "approve", "comment": "ok"}).status_code == 303
    with client.S() as db:
        assert db.get(LeaveRequest, lid).status == "approved"
    # backups
    client.post("/settings/backup/now")
    # path traversal blocked
    assert client.get("/backups/..%2f..%2fetc%2fpasswd").status_code in (404, 422)


def test_csrf_cross_origin_blocked(client):
    r = client.post("/teachers/add", data={"teacher_code": "X", "name": "x", "faculty_id": 1},
                    headers={"origin": "http://evil.example"})
    assert r.status_code == 403


def test_login_lockout(tmp_path):
    with TestClient(web.app, follow_redirects=False) as c:
        web._fails.clear()
        for _ in range(5):
            c.post("/login", data={"username": "admin", "password": "bad"})
        c.post("/login", data={"username": "admin", "password": "ChangeMe123"})  # correct but locked
        assert c.get("/").status_code == 303
        web._fails.clear()
