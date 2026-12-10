import io
from datetime import datetime, date, timedelta
import pytest
from openpyxl import load_workbook, Workbook
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker
from app.db import make_engine, Base, init_db
from app.models import (Teacher, SessionSlot, ClassGroup, Subject, Student, TimetableEntry, TeacherAttendance,
                        LeaveRequest, Holiday)
from app.services import (attendance as att, studentatt as sa, leave, schedule_io, reminders, settings as cfgs)

LAT, LNG = 11.5564, 104.9282
MON = datetime(2026, 12, 7, 7, 4)  # a Monday


def prep(db):
    t = db.scalar(select(Teacher)); t.status, t.telegram_id = "approved", 5; db.commit()
    e = db.scalar(select(TimetableEntry).where(TimetableEntry.teacher_id == t.id, TimetableEntry.weekday == 0))
    return t, e


def checkin(db, t, e, now=MON):
    return att.check_in(db, t, class_id=e.class_id, subject_id=e.subject_id, slot_id=e.slot_id, lat=LAT, lng=LNG,
                        now=now, sent_at=now).record


def test_migration_adds_missing_columns(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path}/old.db")
    with eng.begin() as c:  # old schema without invite_token/notify
        c.execute(text("CREATE TABLE teachers (id INTEGER PRIMARY KEY, teacher_code VARCHAR(30), name VARCHAR(120), "
                       "phone VARCHAR(30), faculty_id INTEGER, telegram_id INTEGER, status VARCHAR(15), role VARCHAR(15), lang VARCHAR(3))"))
        c.execute(text("INSERT INTO teachers (teacher_code,name,faculty_id,status,role,lang) VALUES ('T1','A',1,'approved','teacher','km')"))
    init_db(eng)
    with eng.begin() as c:
        cols = [r[1] for r in c.execute(text("PRAGMA table_info(teachers)"))]
        assert "invite_token" in cols and "notify" in cols
        assert c.execute(text("SELECT notify FROM teachers")).scalar() == 1  # default applied to old rows


def test_settings_db_override(db):
    assert cfgs.get_rules(db).late_after_min == 10
    cfgs.set_value(db, "late_after_min", 20)
    assert cfgs.get_rules(db).late_after_min == 20
    t, e = prep(db)
    n = datetime(2026, 12, 7, 7, 15)  # 15 min late: late with 10, not with 20
    assert not checkin(db, t, e, n).is_late


def test_student_attendance_flow(db):
    t, e = prep(db)
    cls = db.get(ClassGroup, e.class_id)
    for i in range(3):
        db.add(Student(student_code=f"S{i}", name=f"N{i}", class_id=cls.id))
    db.commit()
    ta = checkin(db, t, e)
    rows = sa.open_marks(db, ta, "T")
    assert len(rows) == 3 and all(r.status == "present" for r in rows)
    s0 = rows[0].student_id
    assert sa.cycle_status(db, t, ta.id, s0, now=MON) == "absent"
    assert sa.cycle_status(db, t, ta.id, s0, now=MON) == "late"
    assert sa.cycle_status(db, t, ta.id, s0, now=MON) == "permission"
    assert sa.cycle_status(db, t, ta.id, s0, now=MON) == "present"
    sa.set_status(db, t, ta.id, s0, "permission", now=MON)
    sv = sa.submit(db, t, ta.id, issues=["equipment", "bogus"], now=MON)
    assert sv.issues == "equipment" and sv.submitted_at
    s = sa.summary(db, ta.id)
    assert s["permission"] == 1 and s["present"] == 2 and s["total"] == 3
    assert sa.student_percentages(db, cls.id)[s0] == (0, 0)  # permission excluded from percentage


def test_student_attendance_other_teacher_and_lock(db):
    t, e = prep(db)
    other = db.scalars(select(Teacher)).all()[1]
    db.add(Student(student_code="S9", name="x", class_id=e.class_id)); db.commit()
    ta = checkin(db, t, e)
    rows = sa.open_marks(db, ta, "T")
    with pytest.raises(sa.AttendanceError):
        sa.set_status(db, other, ta.id, rows[0].student_id, "absent", now=MON)
    with pytest.raises(sa.AttendanceError):  # locked 24h after session end
        sa.set_status(db, t, ta.id, rows[0].student_id, "absent", now=MON + timedelta(days=3))
    sa.set_status(db, None, ta.id, rows[0].student_id, "absent", now=MON + timedelta(days=3), by="admin")  # admin override


def test_leave_flow_and_overlap(db):
    t, _ = prep(db)
    lr = leave.create(db, t, "sick", date(2026, 12, 7), days=2, reason="flu")
    assert lr.date_to == date(2026, 12, 8) and lr.status == "pending"
    assert t.id not in leave.on_leave_ids(db, date(2026, 12, 7))
    with pytest.raises(ValueError):
        leave.create(db, t, "personal", date(2026, 12, 8))
    leave.decide(db, lr, True, "admin")
    assert t.id in leave.on_leave_ids(db, date(2026, 12, 8))
    assert t.id not in leave.on_leave_ids(db, date(2026, 12, 9))
    with pytest.raises(ValueError):
        leave.decide(db, lr, False, "admin")


def test_schedule_export_import_roundtrip(db):
    data = schedule_io.build_workbook(db, with_data=True)
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames[:2] == ["Schedule", "Lists"] and wb["Schedule"].max_row > 10
    res = schedule_io.import_workbook(db, data)  # everything already exists -> skipped, no crash/dup
    assert res["ok"] and res["added"] == 0 and res["skipped"] > 0
    res = schedule_io.import_workbook(db, data, replace=True)
    assert res["ok"] and res["added"] > 0
    tpl = schedule_io.build_workbook(db, with_data=False)
    assert load_workbook(io.BytesIO(tpl))["Schedule"].max_row == 3


def test_schedule_import_reports_all_errors_and_applies_nothing(db):
    wb = Workbook(); ws = wb.active; ws.title = "Schedule"
    ws.append(schedule_io.HEAD)
    t = db.scalar(select(Teacher)); c = db.scalar(select(ClassGroup)); j = db.scalar(select(Subject))
    full = schedule_io.class_label(c)
    ws.append([t.teacher_code, "", "Sat", "morning 3", full, j.name, "R1"])
    ws.append(["NOPE", "", "Sat", "morning 3", full, j.name, ""])
    ws.append([t.teacher_code, "", "Sat", "morning 3", full, j.name, "R1"])  # duplicate of row 2
    ws.append([t.teacher_code, "", "Sun", "morning 3", c.name, j.name, ""])   # ambiguous short class name
    buf = io.BytesIO(); wb.save(buf)
    before = len(db.scalars(select(TimetableEntry)).all())
    res = schedule_io.import_workbook(db, buf.getvalue())
    assert not res["ok"] and len(res["errors"]) == 3 and any("several faculties" in e for e in res["errors"])
    assert len(db.scalars(select(TimetableEntry)).all()) == before


def test_reminders_before_missing_end_dedupe(db):
    t, e = prep(db)
    sent = reminders.due_messages(db, datetime(2026, 12, 7, 6, 55))      # 5 min before 07:00 slot
    assert any(m["kind"] == "before" and m["tg_id"] == 5 for m in sent)
    assert not [m for m in reminders.due_messages(db, datetime(2026, 12, 7, 6, 56)) if m["kind"] == "before"]  # dedupe
    miss = reminders.due_messages(db, datetime(2026, 12, 7, 7, 15))
    assert any(m["kind"] == "missing" for m in miss)
    ta = checkin(db, t, e, datetime(2026, 12, 7, 7, 4))
    end = reminders.due_messages(db, datetime(2026, 12, 7, 8, 31))
    assert any(m["kind"] == "end" and m["ta_id"] == ta.id for m in end)


def test_no_reminders_on_leave_or_holiday(db):
    t, e = prep(db)
    leave.decide(db, leave.create(db, t, "sick", date(2026, 12, 7)), True, "a")
    assert not [m for m in reminders.due_messages(db, datetime(2026, 12, 7, 6, 55)) if m["teacher_id"] == t.id]
    db.add(Holiday(day=date(2026, 12, 8), name="x")); db.commit()
    assert reminders.due_messages(db, datetime(2026, 12, 8, 6, 55)) == []
