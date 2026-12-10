"""Bot screens are built by pure functions -> test them without Telegram."""
from datetime import datetime
from sqlalchemy import select
from app.bot import main as bot
from app.bot.i18n import T, tr
from app.models import Teacher, TimetableEntry, Student, SessionSlot
from app.services import attendance as att, studentatt as sa, sessions as ss

MON = datetime(2026, 12, 7, 7, 4)


def _prep(db):
    t = db.scalar(select(Teacher)); t.status, t.telegram_id = "approved", 9; db.commit()
    e = db.scalar(select(TimetableEntry).where(TimetableEntry.teacher_id == t.id, TimetableEntry.weekday == 0))
    for i in range(10):
        db.add(Student(student_code=f"S{i}", name=f"Student {i}", class_id=e.class_id))
    db.commit()
    return t, e


def test_i18n_keys_match_and_format():
    assert set(T["en"]) == set(T["km"]), set(T["en"]) ^ set(T["km"])
    assert "07:04" in tr("km", "checked_in", t="07:04", d=3, late="")


def test_today_view_states(db, monkeypatch):
    t, e = _prep(db)
    monkeypatch.setattr(bot.ss, "now_local", lambda: MON)
    text, kb = bot.today_view(db, t)
    btns = [b for row in kb.inline_keyboard for b in row]
    assert any(b.callback_data.startswith("ses:") and b.text.startswith("⚪") for b in btns)
    assert all(len(b.callback_data.encode()) <= 64 for b in btns)
    ta = att.check_in(db, t, class_id=e.class_id, subject_id=e.subject_id, slot_id=e.slot_id, lat=11.5564, lng=104.9282,
                      now=MON, sent_at=MON).record
    btns = [b for row in bot.today_view(db, t)[1].inline_keyboard for b in row]
    assert any(b.callback_data == f"tact:{ta.id}" and b.text.startswith("🟢") for b in btns)


def test_student_attendance_view_paging_and_survey(db):
    t, e = _prep(db)
    ta = att.check_in(db, t, class_id=e.class_id, subject_id=e.subject_id, slot_id=e.slot_id, lat=11.5564, lng=104.9282,
                      now=MON, sent_at=MON).record
    text, kb = bot.sa_view(db, t, ta, 0)
    rows = kb.inline_keyboard
    assert sum(1 for r in rows if r[0].callback_data.startswith("sa:t:")) == bot.PAGE
    assert "1/2" in [b.text for r in rows for b in r]
    text2, kb2 = bot.sa_view(db, t, ta, 1)
    assert sum(1 for r in kb2.inline_keyboard if r[0].callback_data.startswith("sa:t:")) == 2
    assert all(len(b.callback_data.encode()) <= 64 for r in kb.inline_keyboard for b in r)
    s_text, s_kb = bot.survey_view(db, t, ta)
    assert len(s_kb.inline_keyboard) == len(sa.ISSUES) + 1


def test_settings_and_admin_views(db):
    t, _ = _prep(db)
    text, kb = bot.settings_view(t)
    assert not any(b.callback_data == "adm" for r in kb.inline_keyboard for b in r)  # teacher: no admin button
    t.role = "admin"
    text, kb = bot.settings_view(t)
    assert any(b.callback_data == "adm" for r in kb.inline_keyboard for b in r)
    text, kb = bot.adm_view(db, t)
    assert all(len(b.callback_data.encode()) <= 64 for r in kb.inline_keyboard for b in r)
