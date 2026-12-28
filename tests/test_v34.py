"""v3.4: double period = one scan, too-late block, academic calendar, new reminders, daily report, profiles, web pages."""
import io
from datetime import date, datetime, timedelta

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import delete, select

from app.models import (CalendarEvent, ClassGroup, SessionSlot, Student, Subject, Teacher, TeacherAttendance,
                        TimetableEntry)
from app.services import (attendance as att, profiles, report_daily as rd, reminders, reports as rp,
                          schedule_view as sv, sessions as ss, settings as cfgs)
from tests.test_web import client  # noqa: F401  (fixture)

LAT, LNG = 11.5564, 104.9282
MON = date(2026, 12, 7)  # a Monday
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


def at(h, m, d=MON):
    return datetime.combine(d, datetime.min.time()).replace(hour=h, minute=m)


def double(db, n=2):
    """Teacher with Morning 1..n on Monday, same class + subject (a double period)."""
    t = db.scalar(select(Teacher))
    t.status, t.telegram_id = "approved", 5
    db.execute(delete(TimetableEntry).where(TimetableEntry.teacher_id == t.id))
    slots = db.scalars(select(SessionSlot).where(SessionSlot.shift == "morning").order_by(SessionSlot.number)).all()[:n]
    c, s = db.scalar(select(ClassGroup).where(ClassGroup.faculty_id == t.faculty_id)), db.scalar(select(Subject))
    for sl in slots:
        db.add(TimetableEntry(weekday=0, slot_id=sl.id, class_id=c.id, subject_id=s.id, teacher_id=t.id))
    db.commit()
    return t, slots, c, s


def go_in(db, t, slot, c, s, now):
    return att.check_in(db, t, class_id=c.id, subject_id=s.id, slot_id=slot.id, lat=LAT, lng=LNG, now=now, sent_at=now)


# ------------------------------------------------------------------ double period
def test_one_scan_covers_double_period(db):
    t, (m1, m2), c, s = double(db)
    r = go_in(db, t, m1, c, s, at(7, 3))
    assert r.ok and r.record.slot_id == m1.id and r.record.end_slot_id == m2.id
    assert "1+2" in r.record.slots_label and "07:00-10:00" in r.record.slots_label
    assert ss.covered_slot_ids(db, r.record) == {m1.id, m2.id}
    # the 2nd session is already covered: no duplicate check-in, no "missing" reminder for it
    dup = att.check_out(db, t, lat=LAT, lng=LNG, now=at(9, 58), sent_at=at(9, 58))
    assert dup.ok and not dup.record.early_end          # end is 10:00, not 08:30
    assert go_in(db, t, m2, c, s, at(9, 59)).code == "duplicate"
    assert not [m for m in reminders.due_messages(db, at(8, 45)) if m["teacher_id"] == t.id and m["kind"] == "missing"]
    # report counts the whole scheduled window (capped basis)
    rows = rp.teacher_rows(db, MON, MON, rp.ReportCfg(), teacher_id=t.id)
    assert rows[0]["minutes"] == 175 and "1+2" in rows[0]["slot"]


def test_double_period_can_be_switched_off_and_auto_closes_at_block_end(db):
    t, (m1, m2), c, s = double(db)
    r = go_in(db, t, m1, c, s, at(7, 3))
    assert att.auto_close_open(db, now=at(9, 0)) == 0           # still teaching the 2nd part
    assert att.auto_close_open(db, now=at(10, 31)) == 1
    db.execute(delete(TeacherAttendance)); db.commit()
    cfgs.set_value(db, "double_period", 0)
    r = go_in(db, t, m1, c, s, at(7, 3))
    assert r.ok and r.record.end_slot_id is None


# ------------------------------------------------------------------ too late
def test_too_late_is_blocked(db):
    t, (m1,), c, s = double(db, 1)
    r = go_in(db, t, m1, c, s, at(7, 31))
    assert not r.ok and r.code == "too_late" and r.extra["late_min"] == 31
    assert db.scalar(select(TeacherAttendance)) is None
    ok = go_in(db, t, m1, c, s, at(7, 30))              # exactly at the limit is still allowed (late)
    assert ok.ok and ok.record.is_late and ok.record.late_minutes == 30


def test_too_late_for_first_part_starts_second_part(db):
    t, (m1, m2), c, s = double(db)
    r = go_in(db, t, m1, c, s, at(7, 45))
    assert r.ok and r.record.slot_id == m2.id and r.record.end_slot_id is None
    assert [x.id for x in r.extra["skipped"]] == [m1.id] and not r.record.is_late


def test_too_late_limit_zero_never_blocks(db):
    t, (m1,), c, s = double(db, 1)
    cfgs.set_value(db, "max_late_min", 0)
    assert go_in(db, t, m1, c, s, at(8, 0)).ok


# ------------------------------------------------------------------ reminders
def test_start_last_call_and_missed_reminders(db):
    t, (m1,), c, s = double(db, 1)
    head = db.scalars(select(Teacher).where(Teacher.id != t.id, Teacher.faculty_id == t.faculty_id)).first() or \
        db.scalars(select(Teacher).where(Teacher.id != t.id)).first()
    head.role, head.status, head.telegram_id, head.faculty_id = "head", "approved", 99, t.faculty_id
    db.commit()
    kinds = lambda now: [(m["kind"], m["tg_id"]) for m in reminders.due_messages(db, now) if m["teacher_id"] == t.id]
    assert ("before", 5) in kinds(at(7, 0))                                    # "starts now" (sent as kind before)
    late = kinds(at(7, 12))
    assert ("missing", 5) in late and ("head_missing", 99) in late
    assert ("missing", 5) in kinds(at(7, 26))                                  # last call: closes at 07:30
    missed = kinds(at(7, 31))
    assert ("missed", 5) in missed and ("head_missed", 99) in missed
    assert kinds(at(7, 32)) == []                                              # each only once


def test_supervisors_are_head_of_same_faculty_and_admins(db):
    t = db.scalar(select(Teacher))
    others = db.scalars(select(Teacher).where(Teacher.id != t.id)).all()
    h1, h2, adm = others[0], others[1], others[2]
    fac2 = next(f for f in {x.faculty_id for x in others} if f != t.faculty_id)
    for x, role, fac, tg in ((h1, "head", t.faculty_id, 1), (h2, "head", fac2, 2), (adm, "admin", fac2, 3)):
        x.role, x.faculty_id, x.status, x.telegram_id = role, fac, "approved", tg
    db.commit()
    ids = {h.telegram_id for h in reminders.supervisors(db, t)}
    assert 1 in ids and 3 in ids and 2 not in ids


# ------------------------------------------------------------------ academic calendar
def test_calendar_no_class_days(db):
    t, (m1,), c, s = double(db, 1)
    db.add(CalendarEvent(name="Semester 1", kind="semester", start=date(2026, 11, 1), end=date(2026, 12, 20)))
    db.add(CalendarEvent(name="Exams", kind="exam", start=date(2026, 12, 14), end=date(2026, 12, 18),
                         faculty_id=t.faculty_id))
    db.commit()
    assert ss.no_class_reason(db, MON) is None
    assert ss.no_class_reason(db, date(2026, 12, 21)) == "Outside the semester"
    assert ss.no_class_reason(db, date(2026, 12, 14), t.faculty_id) == "Exams"
    assert ss.no_class_reason(db, date(2026, 12, 14), t.faculty_id + 1) is None  # other faculty still teaches
    assert ss.no_class_reason(db, date(2026, 12, 14)) is None                     # institute-wide check ignores it
    exam_mon = date(2026, 12, 14)
    assert go_in(db, t, m1, c, s, at(7, 3, exam_mon)).code == "holiday"
    assert not [m for m in reminders.due_messages(db, at(6, 55, exam_mon)) if m["teacher_id"] == t.id]


# ------------------------------------------------------------------ daily report
def test_daily_report_summary_and_due(db, monkeypatch):
    t, (m1,), c, s = double(db, 1)
    t2 = db.scalars(select(Teacher).where(Teacher.id != t.id)).first()
    t2.status = "approved"
    db.execute(delete(TimetableEntry).where(TimetableEntry.teacher_id == t2.id))
    db.add(TimetableEntry(weekday=0, slot_id=m1.id, class_id=c.id, subject_id=s.id, teacher_id=t2.id))
    db.commit()
    go_in(db, t, m1, c, s, at(7, 20))                               # late
    summ = rd.summary(db, MON, now=at(18, 0))
    missed = {x["teacher"].id for x in summ["missed"]}
    assert len(summ["late"]) == 1 and t2.id in missed and t.id not in missed
    txt = rd.text(summ)
    assert "Late" in txt and t2.name in txt and "Missed" in txt
    assert load_workbook(io.BytesIO(rd.xlsx(summ))).sheetnames == ["Teachers", "Missed", "Students"]
    assert rd.due(db, at(18, 0)) is None                            # off by default
    cfgs.set_value(db, "report_daily", 1)
    assert rd.due(db, at(17, 59)) is None and rd.due(db, at(18, 0)) == MON
    sent = []
    monkeypatch.setattr(rd.tgs, "admin_chat_ids", lambda db: [("Admin", 1)])
    monkeypatch.setattr(rd.tgs, "send_message", lambda cid, text, html=False: (sent.append(text), (True, "sent"))[1])
    monkeypatch.setattr(rd.tgs, "send_document", lambda cid, data, fn, caption="": (True, "sent"))
    assert rd.run(db, at(18, 1)) == "1/1 sent" and sent
    assert rd.run(db, at(18, 2)) is None                            # once per day


# ------------------------------------------------------------------ profiles & schedule views
def test_profile_helpers(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "PHOTO_DIR", tmp_path)
    assert profiles.parse_day("31/05/2005") == date(2005, 5, 31) == profiles.parse_day("2005-05-31")
    assert profiles.parse_day("31/02/2005") is None and profiles.parse_day("") is None
    assert profiles.gender("F") == "female" and profiles.gender("ប្រុស") == "male" and profiles.gender("?") is None
    with pytest.raises(ValueError):
        profiles.save_photo("student", 1, b"not an image")
    n1 = profiles.save_photo("student", 1, PNG)
    n2 = profiles.save_photo("student", 1, PNG, old=n1)
    assert profiles.photo_file(n1) is None and profiles.photo_file(n2)       # old photo removed
    assert profiles.photo_file("../../.env") is None


def test_week_views_merge_double_periods(db):
    t, (m1, m2), c, s = double(db)
    wk = sv.teacher_week(db, t.id)
    assert len(wk[0]) == 1 and wk[0][0]["n"] == 2 and wk[0][0]["time"] == "07:00-10:00"
    txt = sv.week_text(db, wk, "en", t.name, MON, t.faculty_id, show_teacher=False)
    assert "07:00-10:00" in txt and "double period" in txt
    assert any(r["teacher_id"] == t.id for r in sv.class_week(db, c.id)[0])


def test_conflicts_detects_double_booking(db):
    t, (m1,), c, s = double(db, 1)
    other = db.scalars(select(ClassGroup).where(ClassGroup.id != c.id)).first()
    db.add(TimetableEntry(weekday=0, slot_id=m1.id, class_id=other.id, subject_id=s.id, teacher_id=t.id))
    db.commit()
    assert any(t.name in x and "2 classes" in x for x in sv.conflicts(db))


# ------------------------------------------------------------------ web
def test_web_profile_pages_and_photos(client, tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "PHOTO_DIR", tmp_path)
    with client.S() as db:
        t = db.scalar(select(Teacher))
        st = db.scalar(select(Student)) or Student(student_code="S9", name="Dara", class_id=db.scalar(select(ClassGroup)).id)
        db.add(st); db.commit()
        tid, sid, fac = t.id, st.id, t.faculty_id
    assert client.get(f"/teachers/{tid}").status_code == 200
    r = client.post(f"/teachers/{tid}", data={"name": "T One", "faculty_id": fac, "gender": "female", "dob": "1990-02-03",
                                              "email": "t@x.org", "position": "Lecturer", "degree": "MSc"})
    assert r.status_code == 303
    assert client.post(f"/teachers/{tid}/photo", files={"file": ("a.png", PNG, "image/png")}).status_code == 303
    assert client.post(f"/students/{sid}/photo", files={"file": ("a.txt", b"hello", "text/plain")}).status_code == 303
    with client.S() as db:
        t, st = db.get(Teacher, tid), db.get(Student, sid)
        assert t.gender == "female" and t.dob == date(1990, 2, 3) and t.position == "Lecturer" and t.photo
        assert st.photo is None                                                    # not an image -> refused
        photo = t.photo
    r = client.get(f"/photos/{photo}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert client.get("/photos/..%2F..%2F.env").status_code == 404
    page = client.get(f"/students/{sid}")
    assert page.status_code == 200 and "Registration incomplete" in page.text


def test_web_student_import_extra_columns(client):
    with client.S() as db:
        cid = db.scalar(select(ClassGroup)).id
    wb = Workbook(); ws = wb.active
    ws.append(["id", "name", "phone", "gender", "dob", "parent", "parent_phone", "address", "email"])
    ws.append(["X100", "Sok Dara", "012345678", "M", "31/05/2005", "Sok Mom", "098765432", "Phnom Penh", "d@x.org"])
    buf = io.BytesIO(); wb.save(buf)
    files = {"file": ("s.xlsx", buf.getvalue(), "application/octet-stream")}
    assert client.post(f"/classes/{cid}/students/import", files=files).status_code == 303
    with client.S() as db:
        st = db.scalar(select(Student).where(Student.student_code == "X100"))
        assert st.gender == "male" and st.dob == date(2005, 5, 31) and st.parent_phone == "098765432"


def test_web_calendar_search_check_daily(client):
    assert client.get("/calendar").status_code == 200
    assert client.get("/calendar?month=2026-04").status_code == 200
    r = client.post("/calendar/add", data={"name": "Khmer New Year", "kind": "holiday", "start": "2027-04-14", "end": "2027-04-16"})
    assert r.status_code == 303 and "Khmer New Year" in client.get("/calendar?month=2027-04").text
    assert client.post("/calendar/add", data={"name": "bad", "kind": "holiday", "start": "2027-04-14", "end": "2027-04-01"}).status_code == 303
    tpl = client.get("/calendar/template.xlsx")
    assert tpl.status_code == 200 and tpl.content[:2] == b"PK"
    wb = Workbook(); ws = wb.active
    ws.append(["name", "type", "start", "end", "faculty", "note"])
    ws.append(["Semester 2", "semester", "2027-06-01", "2027-10-30", "", ""])
    ws.append(["Wrong", "party", "2027-06-01", "2027-06-02", "", ""])
    buf = io.BytesIO(); wb.save(buf)
    client.post("/calendar/import", files={"file": ("c.xlsx", buf.getvalue(), "application/octet-stream")})
    with client.S() as db:
        assert not db.scalar(select(CalendarEvent).where(CalendarEvent.name == "Semester 2"))   # one bad row -> nothing saved
        t = db.scalar(select(Teacher)); name = t.name
    r = client.get("/search?q=" + name[:4])
    assert r.status_code in (200, 303)
    assert client.get("/search?q=zzzzzz").status_code == 200
    assert client.get("/timetable/check").status_code == 200
    assert client.get("/reports/daily").status_code == 200
    x = client.get("/reports/daily.xlsx"); assert x.content[:2] == b"PK"
    assert client.post("/reports/daily/settings", data={"on": "1", "hour": 19}).status_code == 303
    assert 'value="19"' in client.get("/reports/daily").text
    assert client.post("/reports/daily/send", data={}).status_code == 303   # no admin linked -> readable message


def test_backup_includes_photos(tmp_path, monkeypatch):
    import sqlite3
    import zipfile
    from app import paths
    from app.services import backup
    dbf = tmp_path / "x.db"
    sqlite3.connect(dbf).close()
    monkeypatch.setattr(backup, "_db_path", lambda: str(dbf))
    monkeypatch.setattr(backup, "BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / "student_1_abc.png").write_bytes(PNG)
    names = zipfile.ZipFile(backup.backup_now()).namelist()
    assert "ppi_attendance.db" in names and "photos/student_1_abc.png" in names


# ------------------------------------------------------------------ test mode
def test_test_mode_allows_any_time_and_is_not_counted(db):
    from app.services import testmode
    from app.models import Holiday
    t, (m1,), c, s = double(db, 1)
    db.add(Holiday(day=MON, name="Holiday")); db.commit()
    assert go_in(db, t, m1, c, s, at(15, 0)).code == "holiday"
    testmode.enable(db, 2, False, now=at(14, 0))
    assert testmode.active(db, at(15, 0)) and not testmode.active(db, at(16, 1))
    r = go_in(db, t, m1, c, s, at(15, 0))                          # holiday, 8 h after start: allowed
    assert r.ok and testmode.is_test(r.record)
    att.check_out(db, t, lat=LAT, lng=LNG, now=at(15, 10), sent_at=at(15, 10))
    r2 = go_in(db, t, m1, c, s, at(15, 20))                        # same session again: old test record replaced
    assert r2.ok and len(db.scalars(select(TeacherAttendance)).all()) == 1
    assert rp.teacher_rows(db, MON, MON, rp.ReportCfg(), teacher_id=t.id) == []    # never in reports
    assert all(x["r"].id != r2.record.id for x in rd.summary(db, MON, at(18, 0))["rows"])
    far = att.check_out(db, t, lat=LAT + 0.1, lng=LNG, now=at(15, 30), sent_at=at(15, 30))
    assert far.code == "outside"                                   # campus still enforced unless "anywhere"
    testmode.enable(db, 2, True, now=at(15, 0))
    assert att.check_out(db, t, lat=LAT + 0.1, lng=LNG, now=at(15, 30), sent_at=at(15, 30)).ok
    assert testmode.purge(db) == 1 and db.scalar(select(TeacherAttendance)) is None
    testmode.disable(db)
    assert not testmode.active(db)


def test_test_mode_pauses_late_reminders(db):
    from app.services import testmode
    t, (m1,), c, s = double(db, 1)
    testmode.enable(db, 2, False, now=at(7, 0))
    kinds = {m["kind"] for m in reminders.due_messages(db, at(7, 12)) if m["teacher_id"] == t.id}
    assert "missing" not in kinds and "head_missing" not in kinds


# ------------------------------------------------------------------ first-use guide
def test_setup_guide_steps_and_demo_removal(db):
    from app.models import User
    from app.services import setup_guide as guide
    from app.web.security import hash_password
    u = User(username="adm", password_hash=hash_password("ChangeMe123")); db.add(u); db.commit()
    st = {s["key"]: s for s in guide.steps(db, u, False)}
    assert not st["password"]["done"] and not st["demo"]["done"] and st["demo"]["extra"]["demo"]["teachers"] > 0
    assert not st["structure"]["done"]                             # only demo classes/subjects so far
    guide.confirm(db, "sessions")
    assert {s["key"]: s for s in guide.steps(db, u, False)}["sessions"]["done"]
    n = guide.delete_demo(db)
    assert n["teachers"] > 0 and not guide.demo_teachers(db)
    assert {s["key"]: s for s in guide.steps(db, u, False)}["demo"]["done"]
    assert not guide.is_done(db)
    guide.finish(db); assert guide.is_done(db)
    guide.restart(db); assert not guide.is_done(db)


def test_web_guide_first_launch_and_test_mode(client):
    from app.services import setup_guide as guide
    with client.S() as db:
        guide.restart(db)
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/setup"
    assert client.get("/").status_code == 200                      # only once per login
    for k in ("welcome", "password", "bot", "demo", "test", "timetable", "reports"):
        page = client.get(f"/setup?step={k}")
        assert page.status_code == 200, k
    assert "📘 Setup guide" in client.get("/teachers").text        # chip in the top bar
    assert client.post("/setup/confirm", data={"key": "welcome", "go_to": "password"}).headers["location"] == "/setup?step=password"
    assert client.post("/settings/test", data={"action": "on", "hours": 2, "anywhere": "1"}).status_code == 303
    assert "TEST MODE" in client.get("/settings").text
    assert client.post("/settings/test", data={"action": "purge"}).status_code == 303
    assert client.post("/settings/test", data={"action": "off", "back": "//evil.example"}).headers["location"] == "/settings#test"
    assert "TEST MODE" not in client.get("/settings").text
    assert client.post("/setup/finish").status_code == 303
    client.get("/teachers"); assert "📘 Setup guide" not in client.get("/teachers").text
    assert client.post("/setup/restart").headers["location"] == "/setup?step=welcome"


# ------------------------------------------------------------------ teacher import (v3.5)
def _teacher_xlsx(rows):
    from app.services.teacher_io import COLS
    wb = Workbook(); ws = wb.active; ws.append(COLS)
    for r in rows:
        ws.append([r.get(c) for c in COLS])
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def test_teacher_import_add_update_and_validate(db):
    from app.services import teacher_io
    from app.models import Faculty
    data = _teacher_xlsx([
        {"teacher_code": 1782000101, "name": "TAING YOEUN", "name_km": "តាំង យឿន", "faculty": "Leadership",
         "faculty_km": "ថ្នាក់ដឹកនាំ", "role": "admin", "gender": "ប្រុស", "date_of_birth": datetime(1978, 9, 10),
         "phone": "012 766 488", "hire_date": "01/10/2003"},
        {"teacher_code": "T9001", "name": "SOK DARA", "faculty": "IT", "gender": "F"},
    ])
    res = teacher_io.import_workbook(db, data)
    assert res["ok"] and res["added"] == 2 and res["faculties_created"] == ["Leadership"]
    t = db.scalar(select(Teacher).where(Teacher.teacher_code == "1782000101"))
    assert t.role == "admin" and t.gender == "male" and t.dob == date(1978, 9, 10) and t.hire_date == date(2003, 10, 1)
    assert t.phone == "012766488" and t.name_km == "តាំង យឿន" and t.invite_token and t.faculty.name_km == "ថ្នាក់ដឹកនាំ"
    # update: empty cells never erase, role unchanged when empty
    res = teacher_io.import_workbook(db, _teacher_xlsx([{"teacher_code": "1782000101", "name": "TAING YOEUN",
                                                         "faculty": "Leadership", "email": "a@b.org"}]))
    t = db.scalar(select(Teacher).where(Teacher.teacher_code == "1782000101"))
    assert res["updated"] == 1 and t.email == "a@b.org" and t.phone == "012766488" and t.role == "admin"
    # all-or-nothing validation
    n = len(db.scalars(select(Teacher)).all())
    bad = teacher_io.import_workbook(db, _teacher_xlsx([
        {"teacher_code": "X1", "name": "A", "faculty": "IT"}, {"teacher_code": "X1", "name": "B", "faculty": "IT"},
        {"teacher_code": "X2", "name": "", "faculty": "IT", "role": "boss", "date_of_birth": "32/13/1990"}]))
    assert not bad["ok"] and len(bad["errors"]) == 2 and len(db.scalars(select(Teacher)).all()) == n
    off = teacher_io.import_workbook(db, _teacher_xlsx([{"teacher_code": "X3", "name": "C", "faculty": "Nowhere"}]),
                                     create_faculties=False)
    assert not off["ok"] and "unknown faculty" in off["errors"][0] and not db.scalar(select(Faculty).where(Faculty.name_en == "Nowhere"))
    assert load_workbook(io.BytesIO(teacher_io.template(db, True))).worksheets[0].max_row >= 3


def test_web_teacher_import(client):
    data = _teacher_xlsx([{"teacher_code": "W1", "name": "WEB ONE", "faculty": "Marketing", "faculty_km": "ម៉ាឃីតធីង"}])
    r = client.post("/teachers/import", data={"create_faculties": "1"}, files={"file": ("t.xlsx", data, "application/octet-stream")})
    assert r.status_code == 200 and "1 added" in r.text and "Marketing" in r.text
    assert client.get("/teachers/template.xlsx").content[:2] == b"PK"
    assert client.get("/teachers/template.xlsx?data=1").content[:2] == b"PK"
    assert "Import teachers from Excel" in client.get("/teachers").text
    assert client.get("/search?q=WEB ON").status_code in (200, 303)
