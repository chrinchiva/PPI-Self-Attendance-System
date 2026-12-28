from datetime import datetime, date, time
from sqlalchemy import select
from app.models import SessionSlot
from app.services import sessions as ss


def test_default_slots_7_sessions_90min(db):
    slots = list(db.scalars(select(SessionSlot).where(SessionSlot.shift != "weekend").order_by(SessionSlot.start)))
    assert len(slots) == 7
    assert len(list(db.scalars(select(SessionSlot).where(SessionSlot.shift == "weekend")))) == 5
    times = [(s.start.strftime("%H:%M"), s.end.strftime("%H:%M")) for s in slots]
    assert times == [("07:00", "08:30"), ("08:30", "10:00"), ("10:00", "11:30"),
                     ("14:00", "15:30"), ("15:30", "17:00"), ("17:30", "19:00"), ("19:00", "20:30")]


def test_late_and_duration():
    st = datetime(2026, 12, 10, 7, 0)
    assert ss.calc_late(st, datetime(2026, 12, 10, 7, 5)) == (False, 5)
    assert ss.calc_late(st, datetime(2026, 12, 10, 7, 25)) == (True, 25)
    assert ss.calc_duration_min(st, datetime(2026, 12, 10, 8, 30)) == 90
    assert ss.calc_early_end(datetime(2026, 12, 10, 8, 30), datetime(2026, 12, 10, 8, 0))
    assert not ss.calc_early_end(datetime(2026, 12, 10, 8, 30), datetime(2026, 12, 10, 8, 25))


def test_current_slot(db):
    s = ss.current_slot(db, datetime(2026, 12, 10, 8, 40))
    assert (s.shift, s.number) == ("morning", 2)
    assert ss.current_slot(db, datetime(2026, 12, 10, 12, 0)) is None
