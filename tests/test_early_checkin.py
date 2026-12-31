"""Early check-in limit, and the Telegram list that shows only the class to start now."""
from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app.bot import main as bot
from app.models import ClassGroup, SessionSlot, Subject, Teacher, TimetableEntry
from app.services import attendance as att, settings as cfgs, testmode

LAT, LNG = 11.5564, 104.9282


def at(h, m):
    return datetime(2026, 12, 7, h, m)  # a Monday


@pytest.fixture()
def day(db, monkeypatch):
    """Monday: Morning 1, Morning 2 (other subject) and Afternoon 1."""
    t = db.scalar(select(Teacher))
    t.status, t.telegram_id, t.lang = "approved", 5, "en"
    db.execute(delete(TimetableEntry).where(TimetableEntry.teacher_id == t.id))
    by = {(s.shift, s.number): s for s in db.scalars(select(SessionSlot))}
    slots = [by["morning", 1], by["morning", 2], by["afternoon", 1]]
    c, subs = db.scalar(select(ClassGroup).where(ClassGroup.faculty_id == t.faculty_id)), db.scalars(select(Subject)).all()[:2]
    for sl, s in zip(slots, (subs[0], subs[1], subs[0])):
        db.add(TimetableEntry(weekday=0, slot_id=sl.id, class_id=c.id, subject_id=s.id, teacher_id=t.id))
    db.commit()
    d = SimpleNamespace(db=db, t=t, slots=slots, c=c, subs=subs)

    def view(now, show_all=False):
        monkeypatch.setattr(bot.ss, "now_local", lambda: now)
        text, kb = bot.today_view(db, t, show_all)
        rows = [b for r in kb.inline_keyboard for b in r]
        d.kb = {b.callback_data: b.text for b in rows}
        return text, [b.text[0] for b in rows if b.callback_data.startswith(("ses:", "tact:"))]

    def go(i, now):
        return att.check_in(db, t, class_id=c.id, subject_id=(subs[0], subs[1], subs[0])[i].id, slot_id=slots[i].id,
                            lat=LAT, lng=LNG, now=now, sent_at=now)
    d.view, d.go = view, go
    return d


def before(slot, minutes):
    return at(slot.start.hour, slot.start.minute).__class__.fromtimestamp(
        at(slot.start.hour, slot.start.minute).timestamp() - minutes * 60)


def test_too_early_is_refused_until_the_window_opens(day):
    r = day.go(2, at(7, 30))                       # afternoon class tapped in the morning
    assert not r.ok and r.code == "too_early" and r.record is None
    assert f"{day.slots[2].start:%H:%M}" in bot._fmt("en", r)
    assert day.go(0, before(day.slots[0], 16)).code == "too_early"
    assert day.go(0, before(day.slots[0], 15)).ok


def test_limit_can_be_changed_or_switched_off(day):
    cfgs.set_value(day.db, "early_in_min", 30)
    assert day.go(0, before(day.slots[0], 31)).code == "too_early"
    cfgs.set_value(day.db, "early_in_min", 0)
    assert day.go(2, at(7, 30)).ok


def test_test_mode_ignores_the_limit(day):
    testmode.enable(day.db, 24, False, now=at(5, 0))
    assert day.go(2, at(7, 30)).ok


def test_list_shows_only_the_class_to_start_now(day):
    text, icons = day.view(at(7, 4))
    assert icons == ["👉"] and "(3)" in day.kb["today:all"]
    text, icons = day.view(at(7, 4), show_all=True)
    assert icons == ["👉", "⚪", "⚪"] and "Hide" in day.kb["today"]


def test_list_through_the_day(day):
    text, icons = day.view(at(5, 0))               # nothing open yet: says what is next and when
    assert icons == [] and f"{before(day.slots[0], 15):%H:%M}" in text and "today:all" in day.kb
    day.go(0, at(7, 0))
    assert day.view(before(day.slots[1], 10))[1] == ["🟢", "👉"]
    end = before(day.slots[1], 2)
    assert att.check_out(day.db, day.t, lat=LAT, lng=LNG, now=end, sent_at=end).ok
    assert day.view(end)[1] == ["👉"]
    late = before(day.slots[1], -31)                # missed, still running: visible, so the teacher sees why
    assert day.view(late)[1] == ["⛔"]
    assert day.view(at(12, 0), show_all=True)[1] == ["✅", "⛔", "⚪"]
    text, icons = day.view(at(23, 0))
    assert icons == [] and "No more" in text


def test_double_period_is_one_button_and_startable_for_its_second_part(day):
    e = day.db.scalar(select(TimetableEntry).where(TimetableEntry.teacher_id == day.t.id,
                                                   TimetableEntry.slot_id == day.slots[1].id))
    e.subject_id = day.subs[0].id
    day.db.commit()
    assert day.view(at(7, 4))[1] == ["👉"] and any("1+2" in x for x in day.kb.values())
    now = at(7, 40)                                 # too late for part 1 only
    assert day.view(now)[1] == ["👉"]
    r = day.go(0, now)
    assert r.ok and r.record.slot_id == day.slots[1].id


def test_all_view_has_no_hide_button_when_nothing_is_hidden(day):
    testmode.enable(day.db, 24, False, now=at(5, 0))
    assert day.view(at(7, 4))[1] == ["👉"] * 3
    assert "today:all" not in day.kb
