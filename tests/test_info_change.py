"""Student change requests: propose -> approve / reject, registration lock, Verified cleared when data changes."""
import asyncio
from datetime import date, datetime
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models import ClassGroup, InfoFix, Outbox, Student, Teacher
from app.services import info_change as ic, profiles, purge
from tests.test_web import client  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 28, 9, 0)
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50


@pytest.fixture(autouse=True)
def photos(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "PHOTO_DIR", tmp_path / "photos")


def student(db, **kw):
    t = db.scalar(select(Teacher))
    t.telegram_id, t.status, t.role = 1001, "approved", "admin"
    d = dict(student_code="Z1", name="Sok", class_id=db.scalar(select(ClassGroup.id)), telegram_id=2001, phone="012345678",
             gender="male", dob=date(2005, 5, 31), parent_phone="099888777", photo="student_1_old.png", lang="en",
             registered_at=NOW, verified_at=NOW)
    st = Student(**{**d, **kw})
    db.add(st); db.commit()
    return st


def test_approve_applies_and_clears_verified(db):
    st = student(db)
    fx = ic.propose(db, st, "phone", "011222333", NOW)
    assert st.phone == "012345678" and st.verified_at                      # nothing changes before approval
    assert db.scalar(select(Outbox).where(Outbox.chat_id == 1001))          # admin told
    assert ic.approve(db, fx, "admin", NOW)
    assert st.phone == "011222333" and st.verified_at is None and fx.status == "done"
    msgs = [o.text for o in db.scalars(select(Outbox).where(Outbox.chat_id == 2001))]
    assert len(msgs) == 2 and "011222333" in msgs[1]                       # notice + new info to confirm
    assert not ic.approve(db, fx, "admin", NOW) and not ic.reject(db, fx, "x")   # handled once only


def test_newer_request_replaces_older_and_reject(db):
    st = student(db)
    a = ic.propose(db, st, "phone", "011000001", NOW)
    other = ic.propose(db, st, "address", "Phnom Penh", NOW)
    b = ic.propose(db, st, "phone", "011000002", NOW)
    assert a.status == "replaced" and other.status == "open" and not ic.approve(db, a, "admin")
    assert ic.pending(db, st) == {"address": "Phnom Penh", "phone": "011000002"}
    assert ic.reject(db, b, "admin", "wrong <number>")
    assert st.phone == "012345678" and st.verified_at and b.reply == "wrong <number>"
    assert "wrong &lt;number&gt;" in db.scalars(select(Outbox).where(Outbox.chat_id == 2001)).all()[-1].text
    assert ic.propose(db, st, "phone", "012345678") is None                # same value


def test_photo_kept_aside_until_approved(db):
    st = student(db)
    st.photo = old = profiles.save_photo("student", st.id, PNG); db.commit()
    p1 = profiles.save_photo("student", st.id, PNG)
    ic.reject(db, ic.propose(db, st, "photo", p1), "admin")
    assert st.photo == old and profiles.photo_file(old) and not profiles.photo_file(p1)
    p2 = profiles.save_photo("student", st.id, PNG)
    assert ic.approve(db, ic.propose(db, st, "photo", p2), "admin")
    assert st.photo == p2 and profiles.photo_file(p2) and not profiles.photo_file(old) and st.verified_at


def test_validation():
    assert ic.parse_value("dob", "31/05/2005") == "2005-05-31" and ic.parse_value("dob", "31/05/2099") is None
    assert ic.parse_value("phone", "012 345 678") == "012345678" and ic.parse_value("phone", "abc") is None
    assert ic.parse_value("gender", "👩 ស្រី") == "female" and ic.parse_value("gender", "👨 Male") == "male"
    assert ic.parse_value("email", "a@b.org") and ic.parse_value("email", "a b") is None


def test_verified_cleared_by_any_edit(db):
    st = student(db)
    st.phone, st.email, st.address = "012345678", "", None; db.commit()
    assert st.verified_at                                                  # same data (empty = empty)
    st.class_id = db.scalars(select(ClassGroup.id)).all()[-1]; db.commit()
    assert st.verified_at                                                  # moved to another class by an admin
    db.expire(st)
    st.name = "Sok"; db.commit()
    assert st.verified_at                                                  # old value not loaded, still equal
    db.expire(st)
    st.name = "Sokha"; db.commit()
    assert st.verified_at is None
    t = db.scalar(select(Teacher)); t.verified_at = NOW; db.commit()
    t.phone = "088"; db.commit()
    assert t.verified_at is None


def test_delete_student_drops_requests(db):
    st = student(db)
    p = profiles.save_photo("student", st.id, PNG)
    ic.propose(db, st, "photo", p)
    purge.delete(db, "student", st.id)
    db.commit()
    assert not db.scalars(select(InfoFix)).all() and not profiles.photo_file(p)


# ------------------------------------------------------------------ bot
class State:
    def __init__(self): self.s, self.d = None, {}
    async def set_state(self, s): self.s = s
    async def update_data(self, **k): self.d.update(k)
    async def get_data(self): return dict(self.d)
    async def clear(self): self.s, self.d = None, {}


class Msg:
    def __init__(self, text=None, uid=2001):
        self.text, self.contact, self.photo, self.from_user, self.out = text, None, None, NS(id=uid), []
    async def answer(self, text, **k): self.out.append((text, k.get("reply_markup")))


@pytest.fixture()
def bot(db, monkeypatch):
    from app.bot import main, outreach_bot, student as sb
    S = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    for m in (main, outreach_bot, sb):
        monkeypatch.setattr(m, "SessionLocal", S)
    return outreach_bot, sb


def test_bot_registration_locked(db, bot):
    ob, sb = bot
    st = student(db)
    m, state = Msg("📝 Complete registration"), State()
    asyncio.run(sb.reg_begin(m, state))
    assert "🔒" in m.out[0][0] and state.s is None
    sb._save(2001, phone="000000000", address="PP")                        # stale state: filled fields stay
    db.expire_all()
    assert st.phone == "012345678" and st.address == "PP"
    st.gender = None; st.verified_at = NOW; db.commit()                    # a missing field may still be filled in
    m = Msg("x"); asyncio.run(sb.reg_begin(m, state))
    assert state.s == sb.SReg.gender
    m = Msg("👩 Female"); asyncio.run(sb.reg_gender(m, state))
    db.expire_all()
    assert st.gender == "female" and st.verified_at is None and state.s == sb.SReg.parent   # dob + phone skipped


def test_bot_new_registration_asks_every_step(db, bot):
    _, sb = bot
    st = student(db, gender="male", photo=None, registered_at=None, verified_at=None)
    assert sb.next_step(st)[0] == "gender" and sb.next_step(st, "dob")[0] == "phone" and sb.next_step(st, "photo") is None


def test_bot_change_request(db, bot):
    ob, _ = bot
    st = student(db)

    def press(data, uid=2001):
        c = NS(data=data, from_user=NS(id=uid), message=Msg(), alerts=[])
        async def answer(text=None, **k): c.alerts.append(text)
        c.answer = answer
        asyncio.run(ob.change_cb(c, state))
        return c
    state = State()
    assert len(press("ch:menu").message.out[0][1].inline_keyboard) == 5
    press("ch:f:phone")
    m = Msg("abc"); asyncio.run(ob.change_value(m, state))
    assert "❌" in m.out[0][0] and state.s == ob.ChS.value
    m = Msg("011 222 333"); asyncio.run(ob.change_value(m, state))
    assert state.s is None and "approves" in m.out[0][0] and ic.pending(db, st) == {"phone": "011222333"}
    press("ch:f:address")
    m = Msg("📊 My attendance"); asyncio.run(ob.change_value(m, state))      # menu button is not an address
    assert state.s is None and "address" not in ic.pending(db, st)
    assert press("ch:f:student_code").message.out == [] and press("ch:menu", uid=1001).message.out == []


# ------------------------------------------------------------------ web
def test_web_approve_reject(client):
    with client.S() as db:
        st = student(db); sid = st.id
        a, b = ic.propose(db, st, "phone", "011222333").id, ic.propose(db, st, "email", "a@b.org").id
        c = InfoFix(kind="student", person_id=sid, text="name wrong", created_at=NOW); db.add(c); db.commit(); c = c.id
    page = client.get("/verify").text
    assert "012345678 → 011222333" in page and page.count("✅ Approve") == 2 and page.count("Mark fixed") == 1
    client.post(f"/verify/fix/{a}/done")                                    # cannot be closed without a decision
    client.post(f"/verify/fix/{a}/approve"); client.post(f"/verify/fix/{b}/reject", data={"reason": "no"})
    client.post(f"/verify/fix/{c}/approve")                                 # free text has nothing to apply
    with client.S() as db:
        st = db.get(Student, sid)
        assert st.phone == "011222333" and st.email is None and st.verified_at is None
        assert [db.get(InfoFix, i).status for i in (a, b, c)] == ["done", "rejected", "open"]
    done = client.get("/verify?status=done").text
    assert "approved by" in done and "rejected by" in done
