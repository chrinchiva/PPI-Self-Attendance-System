"""v3.5: weekend (Sat & Sun) shift and subject Excel import/export/search."""
import io
from datetime import datetime

from openpyxl import load_workbook
from sqlalchemy import select

from app.models import ClassGroup, Faculty, SessionSlot, Subject, Teacher, TimetableEntry
from app.services import sessions as ss, schedule_io, subject_io
from tests.test_web import client  # noqa: F401  (fixture)


def test_weekend_slots_and_rules(db):
    wk = db.scalars(select(SessionSlot).where(SessionSlot.shift == "weekend")).all()
    assert len(wk) == 5 and ss.ensure_weekend_slots(db) == 0          # one-time only
    assert ss.class_days("weekend") == [5, 6] and len(ss.class_days("morning")) == 7
    assert ss.weekend_problem("weekend", "morning", 0) and ss.weekend_problem("morning", "weekend", 2)
    assert ss.weekend_problem("weekend", "weekend", 5) is None and ss.weekend_problem("morning", "morning", 6) is None
    assert ss.current_slot(db, datetime(2026, 12, 7, 7, 40)).shift == "morning"   # Monday: never a weekend session
    assert ss.current_slot(db, datetime(2026, 12, 12, 11, 40)).shift == "weekend"  # Saturday 11:40: only weekend 3 runs


def test_schedule_import_weekend_class(db):
    f = db.scalar(select(Faculty))
    c = ClassGroup(faculty_id=f.id, name="WK", year=1, shift="weekend"); db.add(c); db.commit()
    t = db.scalar(select(Teacher).where(Teacher.faculty_id == f.id))
    sj = Subject(faculty_id=f.id, name="Weekend Subj", year=1); db.add(sj); db.commit()
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = "Schedule"
    ws.append(schedule_io.HEAD)
    ws.append([t.teacher_code, t.name, "Mon", "weekend 1", schedule_io.class_label(c), sj.name, ""])
    ws.append([t.teacher_code, t.name, "Sat", "weekend 1", schedule_io.class_label(c), sj.name, ""])
    buf = io.BytesIO(); wb.save(buf)
    res = schedule_io.import_workbook(db, buf.getvalue())
    assert not res["ok"] and "Saturday or Sunday" in res["errors"][0] and len(res["errors"]) == 1


def test_subject_excel(db):
    data = subject_io.workbook(db, False)
    wb = load_workbook(io.BytesIO(data)); ws = wb["Subjects"]
    assert ws.max_row == 4
    f = db.scalar(select(Faculty))
    ws.append([f.name_en, "3", "Power Systems", "ប្រព័ន្ធថាមពល", "EE301"])
    buf = io.BytesIO(); wb.save(buf)
    res = subject_io.import_workbook(db, buf.getvalue())
    assert res["ok"] and res["added"] == 4
    s = db.scalar(select(Subject).where(Subject.name == "Power Systems"))
    assert (s.year, s.code, s.name_km) == (3, "EE301", "ប្រព័ន្ធថាមពល")
    assert db.scalar(select(Subject).where(Subject.name == "Soft Skills")).year == 0
    again = subject_io.import_workbook(db, buf.getvalue())
    assert again["ok"] and again["added"] == 0 and again["unchanged"] == 4
    ws.append(["Nowhere", "9", "", "", ""])
    buf = io.BytesIO(); wb.save(buf)
    bad = subject_io.import_workbook(db, buf.getvalue())
    assert not bad["ok"] and "unknown faculty" in bad["errors"][0] and "year must be" in bad["errors"][0]
    exp = load_workbook(io.BytesIO(subject_io.workbook(db, True, f.id)))["Subjects"]
    assert any(r[2] == "Power Systems" for r in exp.iter_rows(min_row=2, values_only=True))


def test_web_subjects_and_weekend(client):
    with client.S() as db:
        f = db.scalar(select(Faculty)); fid = f.id
    client.post("/subjects/add", data={"name": "Robotics", "faculty_id": fid, "year": 2, "code": "RB201", "name_km": "រ៉ូបូត"})
    r = client.get("/subjects?q=RB2")
    assert "Robotics" in r.text and "Sample template" in r.text and "All departments" in r.text
    assert client.get("/subjects/template.xlsx").content[:2] == b"PK"
    assert client.get(f"/subjects/export.xlsx?faculty={fid}").content[:2] == b"PK"
    client.post("/classes/add", data={"name": "Weekend A", "faculty_id": fid, "year": 1, "shift": "weekend"})
    with client.S() as db:
        c = db.scalar(select(ClassGroup).where(ClassGroup.name == "Weekend A"))
        sl = db.scalar(select(SessionSlot).where(SessionSlot.shift == "weekend"))
        sj = db.scalar(select(Subject).where(Subject.name == "Robotics"))
        t = db.scalar(select(Teacher).where(Teacher.faculty_id == fid))
        cid, slid, sjid, tid = c.id, sl.id, sj.id, t.id
    page = client.get(f"/timetable?class_id={cid}").text
    assert "<th>Sat</th><th>Sun</th>" in page and "<th>Mon</th>" not in page
    client.post("/timetable/add", data={"class_id": cid, "weekday": 0, "slot_id": slid, "subject_id": sjid, "teacher_id": tid})
    client.post("/timetable/add", data={"class_id": cid, "weekday": 6, "slot_id": slid, "subject_id": sjid, "teacher_id": tid})
    with client.S() as db:
        assert [e.weekday for e in db.scalars(select(TimetableEntry).where(TimetableEntry.class_id == cid))] == [6]
    assert "Weekend (Sat &amp; Sun)" in client.get("/classes").text
    client.post("/settings/slot/add", data={"shift": "weekend", "start": "17:00", "end": "18:30"})
    with client.S() as db:
        new = db.scalar(select(SessionSlot).where(SessionSlot.shift == "weekend", SessionSlot.number == 6))
        assert new is not None; nid = new.id
    client.post(f"/settings/slot/{slid}/delete")       # used by the timetable -> refused
    client.post(f"/settings/slot/{nid}/delete")
    with client.S() as db:
        assert db.get(SessionSlot, slid) and db.get(SessionSlot, nid) is None


def _package(db, sched_rows, extra_class=True):
    from openpyxl import Workbook
    from app.services.teacher_io import COLS as TCOLS
    wb = Workbook(); wb.active.title = "Sessions"
    ws = wb["Sessions"]; ws.append(["shift", "number", "start", "end"]); ws.append(["morning", 1, "07:30", "09:00"])
    ws = wb.create_sheet("Teachers"); ws.append(TCOLS)
    ws.append(["EXT001", "New Person", "នាក់ថ្មី", "Mechatronic X", "មេកាត្រូនិច", "teacher"] + [None] * (len(TCOLS) - 6))
    ws = wb.create_sheet("Classes"); ws.append(["faculty", "faculty_km", "year", "class", "shift"])
    ws.append(["Mechatronic X", "", 2, "D.ME03-2B", "morning"]); ws.append(["Mechatronic X", "", 3, "D.ME02-3A", "weekend"])
    if extra_class:
        ws.append(["", "", "", "", ""])
    ws = wb.create_sheet("Subjects"); ws.append(["faculty", "year", "subject", "subject_km", "code"])
    ws.append(["Mechatronic X", 2, "PLC", None, None]); ws.append(["Mechatronic X", 3, "PLC", None, None])
    ws = wb.create_sheet("Schedule"); ws.append(schedule_io.HEAD)
    for r in sched_rows:
        ws.append(r)
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def test_package_import_joint_class_and_rollback(db):
    from app.services import schedule_view as sv
    joint = [["EXT001", "", "Sat", "weekend 1", "Mechatronic X · Year 3 · D.ME02-3A", "PLC", "Lab1"],
             ["EXT001", "", "Mon", "morning 1", "Mechatronic X · Year 2 · D.ME03-2B", "PLC", "Lab1"]]
    res = schedule_io.import_workbook(db, _package(db, joint))
    assert res["ok"] and res["added"] == 2 and res["classes_added"] == 2 and res["teachers_added"] == 1, res
    m1 = db.scalar(select(SessionSlot).where(SessionSlot.shift == "morning", SessionSlot.number == 1))
    assert m1.start.strftime("%H:%M") == "07:30"
    # joint class: same teacher, same subject + room, two groups, same session -> allowed, schedule check clean
    f = db.scalar(select(Faculty).where(Faculty.name_en == "Mechatronic X"))
    c3 = ClassGroup(faculty_id=f.id, name="D.ME02-3B", year=3, shift="morning"); db.add(c3); db.commit()
    j3 = db.scalar(select(Subject).where(Subject.faculty_id == f.id, Subject.year == 3))
    pair = [["EXT001", "", "Tue", "morning 2", "Mechatronic X · Year 2 · D.ME03-2B", "PLC", "Lab2"],
            ["EXT001", "", "Tue", "morning 2", "Mechatronic X · Year 3 · D.ME02-3B", "PLC", "Lab2"]]
    res = schedule_io.import_workbook(db, _package(db, pair))
    assert res["ok"] and res["added"] == 2 and not sv.conflicts(db)
    # a real clash (other subject) fails and rolls back EVERYTHING from the same file
    n_cls = len(db.scalars(select(ClassGroup)).all())
    bad = [["EXT001", "", "Wed", "morning 3", "Mechatronic X · Year 2 · D.ME03-2B", "PLC", "Lab3"],
           ["EXT001", "", "Wed", "morning 3", "Mechatronic X · Year 3 · D.ME02-3B", "Nope", "Lab3"]]
    from openpyxl import load_workbook as lw
    raw = _package(db, bad)
    wb = lw(io.BytesIO(raw)); wb["Classes"].append(["Mechatronic X", "", 4, "D.ME01-4A", "evening"])
    buf = io.BytesIO(); wb.save(buf)
    res = schedule_io.import_workbook(db, buf.getvalue())
    assert not res["ok"]
    assert len(db.scalars(select(ClassGroup)).all()) == n_cls      # Year 4 class not kept


def test_student_import_all_classes(db):
    from app.services import student_io
    from app.models import Student
    f = db.scalar(select(Faculty))
    a = ClassGroup(faculty_id=f.id, name="B'CE21-4B", year=4, shift="weekend")
    b = ClassGroup(faculty_id=f.id, name="B.CE20-4A", year=4, shift="morning")
    db.add_all([a, b]); db.commit()
    wb = load_workbook(io.BytesIO(student_io.workbook(db)))
    names = student_io.sheet_names(student_io._active(db))
    assert names[a.id] == "B'CE21-4B" and names[a.id] in wb.sheetnames and "Classes" in wb.sheetnames
    assert sum(1 for n in names.values() if n.startswith("C")) >= 2        # demo 'Group A' x faculties -> unique names
    wb[names[a.id]].append(["S1", "Sok", "012", "ស្រី", "31/05/2006", None, "099", None, None])
    wb[names[b.id]].append(["S2", "Dara", None, "M", None])
    buf = io.BytesIO(); wb.save(buf)
    res = student_io.import_workbook(db, buf.getvalue())
    assert res["ok"] and res["added"] == 2 and res["classes"] == 2, res
    s1 = db.scalar(select(Student).where(Student.student_code == "S1"))
    assert s1.class_id == a.id and s1.gender == "female" and s1.dob.year == 2006 and s1.invite_token
    again = student_io.import_workbook(db, buf.getvalue())
    assert again["ok"] and again["added"] == 0 and again["unchanged"] == 2
    wb[names[b.id]].append(["S1", "Sok again"])                            # S1 belongs to another class
    wb[names[b.id]].append(["S3", "", None, "X", "99/99/2000"])
    buf = io.BytesIO(); wb.save(buf)
    bad = student_io.import_workbook(db, buf.getvalue())
    assert not bad["ok"] and len(bad["errors"]) == 2 and "placement" in " ".join(bad["errors"])
    assert db.scalar(select(Student).where(Student.student_code == "S3")) is None


def test_web_students_all_classes(client):
    assert client.get("/classes/students-template.xlsx").content[:2] == b"PK"
    assert "Students of all classes" in client.get("/classes").text
