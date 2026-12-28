"""v3.5: verify information through the bot, corrections, announcements, outbox sender."""
import asyncio
import json
from datetime import date

from sqlalchemy import select

from app.models import (Announcement, CalendarEvent, ClassGroup, InfoFix, Outbox, Student, Teacher)
from app.services import outreach as orc, rollover as ro
from tests.test_web import client  # noqa: F401  (fixture)


def people(db):
    t = db.scalar(select(Teacher))
    t.telegram_id, t.status, t.role, t.lang = 1001, "approved", "admin", "en"
    c = db.scalar(select(ClassGroup))
    s1 = Student(student_code="O1", name="Sok <b>", class_id=c.id, telegram_id=2001, phone="012")
    s2 = Student(student_code="O2", name="Left", class_id=c.id, telegram_id=2002)
    s3 = Student(student_code="O3", name="NoTg", class_id=c.id)
    db.add_all([s1, s2, s3]); db.commit()
    ro.set_status(s2, "dropped", date(2026, 1, 1)); db.commit()
    return t, s1, s2, s3


def test_verify_flow(db):
    t, s1, s2, s3 = people(db)
    n = orc.ask_verify(db, orc.verify_targets(db, "students"))
    assert n == 1                                            # dropped + unlinked skipped
    o = db.scalar(select(Outbox).where(Outbox.chat_id == 2001))
    assert "Sok &lt;b&gt;" in o.text and "012" in o.text     # HTML escaped, own data
    kb = json.loads(o.markup)["inline_keyboard"][0]
    assert kb[0]["callback_data"] == f"vf:ok:s:{s1.id}" and s1.verify_asked_at
    assert orc.confirm(db, "s", s1.id, 9999) is None          # someone else's Telegram
    assert orc.confirm(db, "s", s1.id, 2001).verified_at
    assert orc.verify_targets(db, "students") == []          # already verified
    assert len(orc.verify_targets(db, "students", only_unverified=False)) == 1
    fx = orc.report_fix(db, "s", s1.id, 2001, "Phone: 099 111 222")
    assert fx and db.get(Student, s1.id).verified_at is None
    assert db.scalar(select(Outbox).where(Outbox.ref == "fix", Outbox.chat_id == 1001))   # admin told
    assert orc.report_fix(db, "s", s1.id, 1234, "x") is None
    st = orc.verify_stats(db)
    assert st["fixes_open"] == 1 and st["students"]["linked"] == 1
    assert orc.fixes(db)[0]["url"] == f"/students/{s1.id}"
    km = orc.verify_text(db, "student", s1)
    assert "សូមពិនិត្យ" in km                                 # student lang default km


def test_announce_audiences(db):
    t, s1, s2, s3 = people(db)
    a = orc.announce(db, "Exam week", "Bring ID", "all", date(2026, 12, 30), by="admin")
    assert a.recipients == 2                                 # teacher + 1 active linked student
    assert {o.chat_id for o in db.scalars(select(Outbox).where(Outbox.ref == f"ann:{a.id}"))} == {1001, 2001}
    assert orc.announce(db, "T", "", "teachers").recipients == 1
    assert orc.announce(db, "C", "", f"class:{s1.class_id}").recipients == 1
    assert orc.announce(db, "F", "", f"tfaculty:{t.faculty_id}").recipients == 1
    assert orc.announce(db, "x", "", "nonsense").recipients == 0
    evs, anns = orc.for_person(db, "student", s1, today=a.created_at.date())
    assert [x.title for x in anns][-1] == "Exam week"
    rows = orc.announcement_rows(db)
    assert rows[-1]["queued"] == 2 and "Everyone" in rows[-1]["who"]


def test_flush_outbox(tmp_path, monkeypatch):
    from app.db import make_engine, Base
    from app.seed import seed
    from sqlalchemy.orm import sessionmaker
    eng = make_engine(f"sqlite:///{tmp_path}/o.db")
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng, expire_on_commit=False)()
    seed(db)
    t, s1, s2, s3 = people(db)
    orc.announce(db, "Hi", "", "all")
    orc.ask_verify(db, orc.verify_targets(db, "teachers"))
    from aiogram.exceptions import TelegramForbiddenError
    from app.bot import outreach_bot as ob
    monkeypatch.setattr(ob, "SessionLocal", sessionmaker(bind=eng, expire_on_commit=False))
    sent = []

    class FakeBot:
        async def send_message(self, chat, text, parse_mode=None, reply_markup=None):
            if chat == 2001:
                raise TelegramForbiddenError(method=None, message="bot was blocked by the user")
            sent.append((chat, reply_markup))
    real_sleep = asyncio.sleep
    monkeypatch.setattr(ob.asyncio, "sleep", lambda s: real_sleep(0))
    asyncio.run(ob.flush_outbox(FakeBot()))
    db.expire_all()
    assert all(o.status != "queued" for o in db.scalars(select(Outbox)))
    assert any(o.status == "failed" and "blocked" in o.error for o in db.scalars(select(Outbox)))
    assert any(kb is not None for _, kb in sent)              # verify message kept its buttons


def test_web_verify_and_news(client):
    with client.S() as db:
        t, s1, s2, s3 = people(db)
        tid, sid = t.id, s1.id
    assert "How it works" in client.get("/verify").text
    assert client.post("/verify/ask", data={"who": f"teacher:{tid}", "all_again": "1", "back": "//evil.com"}).headers["location"] == "/verify"
    assert "Send info to verify" in client.get(f"/teachers/{tid}").text
    assert "Relink Telegram" in client.get(f"/students/{sid}").text
    r = client.post("/news", data={"title": "Sports day", "body": "Friday", "audience": "all", "event_day": "2026-12-31",
                                   "add_calendar": "1"})
    assert r.status_code == 303
    with client.S() as db:
        a = db.scalar(select(Announcement))
        assert a.recipients == 2 and db.scalar(select(CalendarEvent).where(CalendarEvent.name == "Sports day"))
    assert "Sports day" in client.get("/news").text
    assert "📢 Announce" in client.get("/calendar?month=2026-12").text
    with client.S() as db:
        fx = InfoFix(kind="student", person_id=sid, text="wrong dob", created_at=a.created_at); db.add(fx); db.commit(); fid = fx.id
    assert "wrong dob" in client.get("/verify").text
    client.post(f"/verify/fix/{fid}/done")
    with client.S() as db:
        assert db.get(InfoFix, fid).status == "done"
