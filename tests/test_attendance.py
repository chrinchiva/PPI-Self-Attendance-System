from datetime import datetime, timedelta
from sqlalchemy import select
from app.models import Teacher, SessionSlot, ClassGroup, Subject
from app.services import attendance as att

LAT, LNG = 11.5564, 104.9282
NOW = datetime(2026, 12, 10, 7, 4)


def _setup(db):
    t = db.scalar(select(Teacher))
    t.status, t.telegram_id = "approved", 111
    db.commit()
    slot = db.scalar(select(SessionSlot).order_by(SessionSlot.start))
    c, s = db.scalar(select(ClassGroup)), db.scalar(select(Subject))
    return t, slot, c, s


def kw(slot, c, s, **o):
    d = dict(class_id=c.id, subject_id=s.id, slot_id=slot.id, lat=LAT, lng=LNG, accuracy=10, now=NOW, sent_at=NOW)
    d.update(o)
    return d


def test_check_in_inside_ok(db):
    t, slot, c, s = _setup(db)
    r = att.check_in(db, t, **kw(slot, c, s))
    assert r.ok and not r.record.is_late and r.record.status == "open"


def test_outside_rejected_no_record(db):
    t, slot, c, s = _setup(db)
    r = att.check_in(db, t, **kw(slot, c, s, lat=LAT + 0.01))
    assert not r.ok and r.code == "outside" and r.distance_m > 1000
    assert r.record is None


def test_pending_teacher_rejected(db):
    t, slot, c, s = _setup(db)
    t.status = "pending"
    assert att.check_in(db, t, **kw(slot, c, s)).code == "not_approved"


def test_late_flag(db):
    t, slot, c, s = _setup(db)
    n = datetime(2026, 12, 10, 7, 30)
    r = att.check_in(db, t, **kw(slot, c, s, now=n, sent_at=n))
    assert r.record.is_late and r.record.late_minutes == 30


def test_old_and_forwarded_location_rejected(db):
    t, slot, c, s = _setup(db)
    assert att.check_in(db, t, **kw(slot, c, s, sent_at=NOW - timedelta(minutes=10))).code == "old_location"
    assert att.check_in(db, t, **kw(slot, c, s, forwarded=True)).code == "forwarded_location"


def test_low_accuracy_flag(db):
    t, slot, c, s = _setup(db)
    r = att.check_in(db, t, **kw(slot, c, s, accuracy=500))
    assert r.ok and "low_accuracy" in r.record.flags


def test_duplicate_and_one_open(db):
    t, slot, c, s = _setup(db)
    assert att.check_in(db, t, **kw(slot, c, s)).ok
    assert att.check_in(db, t, **kw(slot, c, s)).code == "already_open"
    att.check_out(db, t, lat=LAT, lng=LNG, now=NOW + timedelta(minutes=90), sent_at=NOW + timedelta(minutes=90))
    assert att.check_in(db, t, **kw(slot, c, s)).code == "duplicate"


def test_check_out_duration_and_outside(db):
    t, slot, c, s = _setup(db)
    att.check_in(db, t, **kw(slot, c, s))
    end = datetime(2026, 12, 10, 8, 30)
    assert att.check_out(db, t, lat=LAT + 0.01, lng=LNG, now=end, sent_at=end).code == "outside"
    r = att.check_out(db, t, lat=LAT, lng=LNG, now=end, sent_at=end)
    assert r.ok and r.record.duration_min == 86 and not r.record.early_end


def test_early_end_and_auto_close(db):
    t, slot, c, s = _setup(db)
    att.check_in(db, t, **kw(slot, c, s))
    e = datetime(2026, 12, 10, 7, 40)
    assert att.check_out(db, t, lat=LAT, lng=LNG, now=e, sent_at=e).record.early_end
    t2 = db.scalars(select(Teacher)).all()[1]
    t2.status = "approved"
    from app.services import settings as cfgs
    cfgs.set_value(db, "double_period", 0)  # single session (double periods are tested in test_v34.py)
    att.check_in(db, t2, **kw(slot, c, s))
    assert att.auto_close_open(db, now=datetime(2026, 12, 10, 9, 0)) == 1
    assert db.scalar(select(att.TeacherAttendance).where(att.TeacherAttendance.teacher_id == t2.id)).missing_checkout


def test_same_coords_flag(db):
    t, slot, c, s = _setup(db)
    att.check_in(db, t, **kw(slot, c, s))
    att.check_out(db, t, lat=LAT, lng=LNG, now=NOW + timedelta(minutes=80), sent_at=NOW + timedelta(minutes=80))
    slot2 = db.scalars(select(SessionSlot).where(SessionSlot.shift != "weekend").order_by(SessionSlot.start)).all()[1]
    n = datetime(2026, 12, 10, 8, 35)
    r = att.check_in(db, t, **kw(slot2, c, s, now=n, sent_at=n))
    assert "same_coords" in r.record.flags
