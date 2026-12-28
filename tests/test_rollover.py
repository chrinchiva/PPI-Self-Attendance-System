"""v3.5: new academic year / semester - promote, graduate, archive, drop-outs, placement sheet. History is kept."""
import io
from datetime import date, datetime

from openpyxl import load_workbook
from sqlalchemy import select

from app.models import ClassGroup, Faculty, Student, StudentAttendance, Subject, Teacher, TimetableEntry, SessionSlot
from app.services import rollover as ro, student_self as ssf
from tests.test_web import client  # noqa: F401  (fixture)

TODAY = date(2026, 10, 1)


def setup_two(db):
    f = db.scalar(select(Faculty))
    y1 = ClassGroup(faculty_id=f.id, name="RX", year=1, shift="morning")
    y2 = ClassGroup(faculty_id=f.id, name="RX", year=2, shift="morning")
    db.add_all([y1, y2]); db.flush()
    a = Student(student_code="R1", name="One", class_id=y1.id)
    b = Student(student_code="R2", name="Two", class_id=y1.id)
    c = Student(student_code="R3", name="Three", class_id=y2.id)
    db.add_all([a, b, c]); db.flush()
    t, sj, sl = db.scalar(select(Teacher)), db.scalar(select(Subject)), db.scalar(select(SessionSlot))
    db.add(TimetableEntry(weekday=0, slot_id=sl.id, class_id=y1.id, subject_id=sj.id, teacher_id=t.id))
    db.commit()
    return y1, y2, a, b, c


def test_new_year_promote_graduate_and_history(db):
    y1, y2, a, b, c = setup_two(db)
    ro.set_status(b, "dropped", TODAY); db.commit()
    acts = {k.id: "keep" for k in ro.active_classes(db)}
    acts.update({y1.id: "promote", y2.id: "graduate"})
    res = ro.new_year(db, acts, "2025-2026", "2026-2027", today=TODAY)
    assert res["ok"] and res["promoted"] == 1 and res["students_moved"] == 1 and res["students_graduated"] == 1
    db.expire_all()
    nc = db.get(ClassGroup, res["new_classes"][0])
    assert (nc.year, nc.name, nc.term, nc.active) == (2, "RX", "2026-2027", True)
    assert db.get(Student, a.id).class_id == nc.id                 # active student moved up
    assert db.get(Student, b.id).class_id == y1.id                 # drop-out stays with the old class
    st_c = db.get(Student, c.id)
    assert st_c.status == "graduated" and st_c.left_on == TODAY
    old = db.get(ClassGroup, y1.id)
    assert not old.active and old.term == "2025-2026" and ro.label(old).endswith("(2025-2026)")
    assert not db.scalar(select(TimetableEntry).where(TimetableEntry.class_id == y1.id))
    assert y1.id not in {k.id for k in ro.active_classes(db)}


def test_new_year_validation(db):
    y1, y2, a, b, c = setup_two(db)
    keep = {k.id: "keep" for k in ro.active_classes(db)}
    bad = ro.new_year(db, {**keep, y1.id: "promote"}, today=TODAY)       # lands on Y2 RX that is kept
    assert not bad["ok"] and "already exists" in bad["errors"][0]
    bad = ro.new_year(db, {**keep, y1.id: "archive"}, today=TODAY)       # still has active students
    assert not bad["ok"] and "active students" in bad["errors"][0]
    y2.year = 6; db.commit()
    bad = ro.new_year(db, {**keep, y2.id: "promote"}, today=TODAY)
    assert not bad["ok"] and "cannot be promoted" in bad["errors"][0]
    assert all(k.active for k in (db.get(ClassGroup, y1.id), db.get(ClassGroup, y2.id)))


def test_bulk_and_placement(db):
    y1, y2, a, b, c = setup_two(db)
    assert ro.bulk(db, [a.id, b.id], f"move:{y2.id}", today=TODAY)["changed"] == 2
    assert db.get(Student, a.id).class_id == y2.id
    assert ro.bulk(db, [a.id], "dropped", today=TODAY)["changed"] == 1 and db.get(Student, a.id).left_on == TODAY
    assert not ro.bulk(db, [a.id], "move:999999")["ok"]
    wb = load_workbook(io.BytesIO(ro.placement_workbook(db)))
    ws = wb["Students"]
    rows = {r[0]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    assert {"R1", "R2", "R3"} <= set(rows)
    for r in ws.iter_rows(min_row=2):
        if r[0].value == "R1":
            r[4].value = ro.label(y1)              # moving a dropped student back -> active
        if r[0].value == "R3":
            r[5].value = "dropped"
    buf = io.BytesIO(); wb.save(buf)
    res = ro.import_placement(db, buf.getvalue(), today=TODAY)
    assert res["ok"] and res["moved"] == 1 and res["dropped"] == 1 and res["reactivated"] == 1
    db.expire_all()
    assert db.get(Student, a.id).status == "active" and db.get(Student, a.id).class_id == y1.id
    assert db.get(Student, c.id).status == "dropped"
    ws.cell(2, 5).value = "No such class"; ws.cell(3, 1).value = "NOPE"
    buf = io.BytesIO(); wb.save(buf)
    bad = ro.import_placement(db, buf.getvalue(), today=TODAY)
    assert not bad["ok"] and len(bad["errors"]) == 2


def test_inactive_student_blocked(db):
    y1, y2, a, b, c = setup_two(db)
    ro.set_status(a, "dropped", TODAY); a.invite_token = "tok1"; db.commit()
    assert ssf.link(db, "tok1", 777)[0] == "stu_left"
    assert ssf.check_in(db, a, lat=11.5564, lng=104.9282).code == "stu_left"


def test_web_rollover(client, monkeypatch):
    from app.web import main as web
    monkeypatch.setattr(web.backup, "backup_now", lambda *a, **k: None)  # never touch the real data folder
    assert "Start new academic year" in client.get("/rollover").text
    assert client.get("/rollover/placement.xlsx").content[:2] == b"PK"
    assert "New year / semester" in client.get("/classes").text
    r = client.post("/rollover/new-year", data={"old_term": "a", "new_term": "b"})  # no confirm tick -> nothing
    assert r.status_code in (200, 303)
    with client.S() as db:
        cls = ro.active_classes(db)
        acts = {f"act_{k.id}": "keep" for k in cls}
    r = client.post("/rollover/new-year", data={"confirm": "1", "old_term": "2025-2026", "new_term": "2026-2027", **acts})
    assert r.status_code == 200 and "New year started" in r.text
