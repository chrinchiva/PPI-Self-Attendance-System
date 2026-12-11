import io
from datetime import datetime, date
import httpx
from openpyxl import load_workbook
from sqlalchemy import select
from app.models import Student, StudentAttendance, Teacher
from app.services import reports as rp, attendance as att, studentatt as sa, settings as cfgs, telegram_send as tgs, report_auto, backup
from tests.test_services2 import prep, checkin, MON, LAT, LNG
from tests.test_web import client  # noqa: F401


def session_with_times(db, cin, cout):
    t, e = prep(db)
    ta = checkin(db, t, e, cin)
    att.check_out(db, t, lat=LAT, lng=LNG, now=cout, sent_at=cout) if cout else None
    return t, e, ta


def test_teaching_minutes_bases(db):
    session_with_times(db, datetime(2026, 12, 7, 7, 20), datetime(2026, 12, 7, 8, 50))  # slot 07:00-08:30
    d = date(2026, 12, 7)
    for basis, expect in (("capped", 70), ("actual", 90), ("scheduled", 90)):
        cfg = rp.ReportCfg(basis=basis)
        rows = rp.teacher_rows(db, d, d, cfg)
        assert len(rows) == 1 and rows[0]["minutes"] == expect, basis
    assert rp.teacher_rows(db, d, d, rp.ReportCfg(basis="capped", min_minutes=80))[0]["minutes"] == 0   # below the minimum
    assert rp.teacher_rows(db, date(2026, 12, 8), date(2026, 12, 9), rp.ReportCfg()) == []


def test_open_session_counts_zero_and_grouping(db):
    t, e, ta = session_with_times(db, MON, None)
    rows = rp.teacher_rows(db, None, None, rp.ReportCfg())
    assert rows[0]["minutes"] == 0 and rows[0]["flag"] == "no check-out"
    cfg = rp.ReportCfg()
    s = rp.teacher_summary(rows, "month", cfg)
    assert s[0]["bucket"] == "2026-12" and s[0]["open"] == 1
    assert rp.bucket(date(2026, 12, 9), "week").startswith("2026-12-07")
    tot = rp.totals(s, cfg)
    assert tot["sessions"] == 1 and rp.hm(125) == "2:05"


def test_student_summary_and_percentage(db):
    t, e, ta = session_with_times(db, MON, datetime(2026, 12, 7, 8, 30))
    for i, st in enumerate(["present", "late", "absent", "permission"]):
        s = Student(student_code=f"S{i}", name=f"Stu{i}", class_id=e.class_id); db.add(s); db.flush()
        db.add(StudentAttendance(ta_id=ta.id, student_id=s.id, day=ta.day, class_id=e.class_id, status=st, updated_at=MON))
    db.commit()
    rows = rp.student_rows(db, None, None)
    assert len(rows) == 4
    by_class = rp.student_summary(rows, "class")[0]
    assert (by_class["present"], by_class["late"], by_class["absent"], by_class["permission"]) == (1, 1, 1, 1)
    assert by_class["pct"] == round(100 * 2 / 3, 1)            # permission excluded
    assert len(rp.student_summary(rows, "month")) == 1 and len(rp.student_summary(rows, "subject")) == 1
    assert len(rp.student_summary(rows, "teacher")) == 1 and len(rp.student_summary(rows, "student")) == 4
    assert rp.sort_student(rp.student_summary(rows, "student"), "pct")[0]["pct"] == 0.0


def test_exports_open_correctly(db):
    t, e, ta = session_with_times(db, MON, datetime(2026, 12, 7, 8, 30))
    cfg = rp.ReportCfg()
    rows = rp.teacher_rows(db, None, None, cfg)
    summ = rp.teacher_summary(rows, "total", cfg); tot = rp.totals(summ, cfg)
    x = rp.teacher_xlsx(rows, summ, tot, "T", "S", cfg)
    wb = load_workbook(io.BytesIO(x)); assert wb.sheetnames == ["Summary", "Details"]
    assert wb["Summary"].cell(5, 1).value == t.name and wb["Summary"].cell(6, 1).value == "TOTAL"
    pdf = rp.teacher_pdf(summ, tot, "ការបញ្ជាក់ Report", "Dec", cfg)
    assert pdf[:5] == b"%PDF-" and len(pdf) > 5000
    assert rp.student_pdf([], "class", "x", "y")[:5] == b"%PDF-"


def test_telegram_send_and_admin_lookup(db, monkeypatch):
    t = db.scalar(select(Teacher)); t.role, t.status, t.telegram_id = "admin", "approved", 4242; db.commit()
    assert tgs.admin_chat_ids(db) == [(t.name, 4242)]
    calls = []

    def fake_post(url, **kw):
        calls.append((url, kw["data"]["chat_id"], kw["files"]["document"][0]))
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("BOT_TOKEN", "123456789:" + "A" * 35)
    res = tgs.send_to_admins(db, [("a.pdf", b"x"), ("b.xlsx", b"y")], "cap")
    assert [r[1] for r in res] == [True, True] and [c[2] for c in calls] == ["a.pdf", "b.xlsx"] and calls[0][1] == "4242"
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(400, json={"ok": False, "description": "chat not found"}, request=httpx.Request("POST", url)))
    assert tgs.send_to_admins(db, [("a.pdf", b"x")], "")[0][2] == "chat not found"


def test_auto_report_schedule(db, monkeypatch):
    assert report_auto.due(db, datetime(2026, 12, 7, 9, 0)) is None              # off
    cfgs.set_text(db, "report_auto", "weekly")
    assert report_auto.due(db, datetime(2026, 12, 7, 7, 59)) is None             # before 08:00
    assert report_auto.due(db, datetime(2026, 12, 8, 9, 0)) is None              # not Monday
    key, s, e = report_auto.due(db, datetime(2026, 12, 7, 8, 5))
    assert (s, e) == (date(2026, 11, 30), date(2026, 12, 6))
    t = db.scalar(select(Teacher)); t.role, t.status, t.telegram_id = "admin", "approved", 1; db.commit()
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(200, json={"ok": True}, request=httpx.Request("POST", url)))
    monkeypatch.setenv("BOT_TOKEN", "123456789:" + "A" * 35)
    assert report_auto.run(db, datetime(2026, 12, 7, 8, 5)) == "3/3 sent"
    assert report_auto.run(db, datetime(2026, 12, 7, 8, 6)) is None              # only once per week
    cfgs.set_text(db, "report_auto", "monthly")
    assert report_auto.due(db, datetime(2027, 1, 1, 8, 0))[1:] == (date(2026, 12, 1), date(2026, 12, 31))


def test_backup_destinations(db, tmp_path, monkeypatch):
    nas = tmp_path / "nas"
    cfgs.set_text(db, "backup_folder_on", "1"); cfgs.set_text(db, "backup_folder", str(nas)); cfgs.set_text(db, "backup_keep", "2")
    assert backup.test_destinations(db)[0][1] is True and not (nas / "ppi-connection-test.zip").exists()
    z = tmp_path / "ppi_20260101_000000.zip"
    for i in range(3):
        z2 = tmp_path / f"ppi_2026010{i}_000000.zip"; z2.write_bytes(b"x")
        backup.push_all(db, str(z2))
    assert len([f for f in nas.iterdir() if f.name.startswith("ppi_2026")]) == 2     # retention
    # WebDAV
    cfgs.set_text(db, "backup_folder_on", "0"); cfgs.set_text(db, "backup_webdav_on", "1"); cfgs.set_text(db, "backup_webdav_url", "https://nas:5006/b")
    seen = {}
    monkeypatch.setattr(httpx, "put", lambda url, **kw: seen.update(url=url, auth=kw["auth"]) or httpx.Response(201, request=httpx.Request("PUT", url)))
    monkeypatch.setenv("WEBDAV_PASSWORD", "pw")
    assert backup.push_all(db, str(tmp_path / "ppi_20260102_000000.zip"))[0][1] is True
    assert seen["url"] == "https://nas:5006/b/ppi_20260102_000000.zip"
    cfgs.set_text(db, "backup_folder_on", "1"); cfgs.set_text(db, "backup_folder", "")
    assert backup.push_all(db, str(z))[0][1] is False                                   # empty folder reported, no crash


def test_web_reports(client, monkeypatch):
    assert client.get("/reports").status_code == 200
    for u in ("/reports?kind=students&by=subject&range=all", "/reports?range=lastmonth&group=week&sort=hours",
              "/reports?kind=teachers&start=&end=", "/reports?kind=students&sort=pct&year=2"):
        assert client.get(u).status_code == 200, u
    r = client.get("/reports/export?fmt=xlsx&kind=teachers&range=all"); assert r.status_code == 200 and r.content[:2] == b"PK"
    r = client.get("/reports/export?fmt=pdf&kind=students&range=all"); assert r.content[:5] == b"%PDF-"
    assert client.post("/reports/settings", data={"basis": "actual", "min_minutes": 5, "period_min": 60, "auto": "weekly"}).status_code == 303
    page = client.get("/reports").text
    assert "1 teaching period" in page and 'value="60"' in page
    # sending with no admin linked -> readable message, no crash
    r = client.post("/reports/send", data={"kind": "teachers", "range": "all", "fmt": "pdf"}); assert r.status_code == 303
    assert client.post("/settings/backup/destinations", data={"folder_on": "1", "folder": "Z:\\x", "keep": 5}).status_code == 303
    assert client.post("/settings/backup/test").status_code == 303 and client.get("/settings").status_code == 200
