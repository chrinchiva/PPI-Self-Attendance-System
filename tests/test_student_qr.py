from datetime import datetime, timedelta
from sqlalchemy import select
from app.models import Student, StudentAttendance, Setting
from app.services import student_self as ssf, studentatt as sa, settings as cfgs, attendance as att
from tests.test_services2 import prep, checkin, MON, LAT, LNG
from tests.test_web import client  # noqa: F401  (fixture)


def a_student(db, e):
    st = Student(student_code="S1", name="Sok", class_id=e.class_id, invite_token=ssf.new_token())
    db.add(st); db.commit()
    return st


def test_link_is_single_use(db):
    t, e = prep(db)
    st = a_student(db, e)
    assert st.invite_token
    tok = st.invite_token
    code, s = ssf.link(db, tok, 777)
    assert s and s.telegram_id == 777
    code2, _ = ssf.link(db, tok, 888)
    assert code2 == "invite_bad"            # QR dies after use
    assert ssf.qr_url("bot", s) is None     # linked => no QR


def test_check_in_flow(db):
    t, e = prep(db)
    st = a_student(db, e)
    ssf.link(db, st.invite_token, 777)
    # no open teacher session yet
    r = ssf.check_in(db, st, lat=LAT, lng=LNG, now=MON, sent_at=MON)
    assert not r.ok and r.code == "no_session"
    checkin(db, t, e)
    # far away => rejected, nothing stored
    r = ssf.check_in(db, st, lat=LAT + 0.05, lng=LNG, now=MON, sent_at=MON)
    assert not r.ok and r.code == "outside"
    assert db.scalar(select(StudentAttendance).where(StudentAttendance.student_id == st.id, StudentAttendance.method == "self")) is None
    # at campus => present, marked self
    r = ssf.check_in(db, st, lat=LAT, lng=LNG, now=MON + timedelta(minutes=2), sent_at=MON + timedelta(minutes=2))
    assert r.ok and r.code == "student_in"
    m = db.scalar(select(StudentAttendance).where(StudentAttendance.student_id == st.id))
    assert m.method == "self" and m.status in ("present", "late") and m.distance_m is not None
    # second time
    r = ssf.check_in(db, st, lat=LAT, lng=LNG, now=MON + timedelta(minutes=3), sent_at=MON + timedelta(minutes=3))
    assert r.code == "already"
    assert ssf.my_attendance(db, st)


def test_permission_blocks_self_checkin(db):
    t, e = prep(db)
    rec = checkin(db, t, e)
    st = a_student(db, e)
    sa.open_marks(db, rec, 'test')
    m = db.scalar(select(StudentAttendance).where(StudentAttendance.student_id == st.id))
    m.status = "permission"; db.commit()
    ssf.link(db, st.invite_token, 5)
    r = ssf.check_in(db, st, lat=LAT, lng=LNG, now=MON, sent_at=MON)
    assert not r.ok and r.code == "permission"


def test_default_absent_setting(db):
    t, e = prep(db)
    a_student(db, e)
    rec = checkin(db, t, e)
    cfgs.set_value(db, "student_default_absent", "1")
    sa.open_marks(db, rec, 'test')
    ms = db.scalars(select(StudentAttendance).where(StudentAttendance.ta_id == rec.id)).all()
    assert ms and all(m.status == "absent" for m in ms)


def test_web_year_qr_status(client):
    # classes filter by year/faculty
    r = client.get("/classes?faculty=1&year=2"); assert r.status_code == 200 and "Year 2" in r.text
    assert "No classes" in client.get("/classes?year=6").text
    r = client.post("/classes/add", data={"name": "Group Z", "faculty_id": 1, "year": 3, "shift": "morning"})
    assert r.status_code == 303
    assert "Group Z" in client.get("/classes?year=3").text
    # subjects per year
    r = client.post("/subjects/add", data={"name": "Math Y1", "faculty_id": 1, "year": 1}); assert r.status_code == 303
    assert "Math Y1" in client.get("/subjects?faculty=1&year=1").text
    assert "Math Y1" not in client.get("/subjects?faculty=1&year=2").text
    # bot status offline until a heartbeat exists, then online
    j = client.get("/api/status").json(); assert j["bot"]["online"] is False
    with client.S() as db:
        from datetime import timezone
        cfgs.set_text(db, "bot_heartbeat", datetime.now(timezone.utc).isoformat()); cfgs.set_text(db, "bot_username", "ppi_test_bot")
    j = client.get("/api/status").json(); assert j["bot"]["online"] and j["bot"]["username"] == "ppi_test_bot"
    # QR pages
    with client.S() as db:
        db.add(Student(student_code="S1", name="Sok", class_id=1, invite_token=ssf.new_token())); db.commit()
    assert client.get("/classes/1/qr").status_code == 200
    assert "<svg" in client.get("/classes/1/qr").text
    r = client.get("/students/1/qr.svg"); assert r.status_code == 200 and "svg" in r.headers["content-type"]
    assert client.post("/students/1/qr/reset").status_code == 303
    # secure headers: referrer must be sent to map tiles
    assert client.get("/map").headers["referrer-policy"] == "strict-origin-when-cross-origin"
