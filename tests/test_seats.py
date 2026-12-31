"""Sample students: cards per class -> scan -> own information -> admin verifies -> locked."""
import asyncio
import io
import re
from datetime import date, datetime
from types import SimpleNamespace as NS

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.bot import outreach_bot as ob, student as sb
from app.models import ClassGroup, Outbox, Student, StudentAttendance, Teacher, TimetableEntry
from app.services import attendance as att, info_change as ic, outreach as orc, profiles, rollover, seats, student_io, \
    student_self as ssf, studentatt as sa
from tests.test_info_change import Msg, State
from tests.test_web import client  # noqa: F401  (fixture)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
MON = datetime(2026, 12, 7, 7, 4)


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "PHOTO_DIR", tmp_path / "photos")


@pytest.fixture()
def bot(db, monkeypatch):
    S = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(sb, "SessionLocal", S); monkeypatch.setattr(ob, "SessionLocal", S)

    async def photo(m): return PNG if m.text == "PHOTO" else None
    from app.bot import main
    monkeypatch.setattr(main, "download_photo", photo)


def cards(db, n=3):
    cid = db.scalar(select(TimetableEntry.class_id).where(TimetableEntry.weekday == 0))
    assert seats.create(db, cid, n) == n
    return cid, db.scalars(select(Student).where(Student.class_id == cid, Student.seat != "").order_by(Student.seat_no)).all()


def claim(db, st, tg=2001, **kw):
    assert ssf.link(db, st.invite_token, tg) == ("stu_ok", st)
    for k, v in kw.items():
        setattr(st, k, v)
    db.commit()


FULL = dict(name="Sok Dara", gender="male", dob=date(2006, 5, 1), phone="012345678", parent_phone="099888777", photo="x.png",
            student_code="IT-77", lang="en")


def say(handler, state, text):
    m = Msg(text)
    asyncio.run(handler(m, state))
    return m


def press(data, state, cb=None, uid=2001):
    c = NS(data=data, from_user=NS(id=uid), message=Msg(), alerts=[])
    async def answer(text=None, **k): c.alerts.append(text)
    c.answer = answer
    asyncio.run((cb or sb.seat_cb)(c, state))
    return c


# ------------------------------------------------------------------ cards
def test_numbers_continue_and_cards_are_unique(db):
    cid, a = cards(db, 3)
    assert [s.name for s in a] == ["Student 1", "Student 2", "Student 3"] and len({s.invite_token for s in a}) == 3
    claim(db, a[2], **FULL); seats.verify(db, a[2])
    assert seats.create(db, cid, 2) == 2                                    # card 3 was used: next are 4 and 5
    assert db.scalars(select(Student.name).where(Student.seat != "").order_by(Student.seat_no)).all()[-2:] == ["Student 4", "Student 5"]
    assert seats.create(db, cid, 10_000) == seats.MAX_PER_CLASS - 4         # limited
    assert seats.delete_free(db, cid) == seats.MAX_PER_CLASS
    assert db.scalar(select(Student).where(Student.student_code == "IT-77"))  # real student stays
    assert seats.create(db, 99999, 5) == 0


def test_unscanned_cards_are_not_students(db):
    cid, a = cards(db, 3)
    before = rollover.active_counts(db).get(cid, 0)
    t = db.scalar(select(Teacher).join(TimetableEntry, TimetableEntry.teacher_id == Teacher.id).where(
        TimetableEntry.class_id == cid, TimetableEntry.weekday == 0))
    t.status = "approved"; db.commit()
    e = db.scalar(select(TimetableEntry).where(TimetableEntry.teacher_id == t.id, TimetableEntry.weekday == 0))
    ta = att.check_in(db, t, class_id=cid, subject_id=e.subject_id, slot_id=e.slot_id, lat=11.5564, lng=104.9282, now=MON, sent_at=MON).record
    assert not {s.id for s in a} & {m.student_id for m in sa.open_marks(db, ta, "x", MON)}
    ws = load_workbook(io.BytesIO(student_io.workbook(db, with_data=True)))
    assert not any(str(r[0]).startswith("SMP-") for sh in ws for r in sh.iter_rows(values_only=True) if r)
    claim(db, a[0])                                                          # scanned during the lesson: now a student
    assert a[0].id in {m.student_id for m in sa.open_marks(db, ta, "x", MON)}
    assert rollover.active_counts(db)[cid] == before + 1


# ------------------------------------------------------------------ Telegram
def test_student_enters_own_information_then_admin_locks_it(db, bot):
    _, (st, *_) = cards(db)
    claim(db, st, lang="en")
    state = State()
    m = Msg(); asyncio.run(sb.reg_start(m, state, "en"))
    assert "9" in m.out[0][0] and m.out[1][0].startswith("1) Your full name") and state.s == sb.SReg.name
    assert "❌" in say(sb.reg_name, state, "Student 5").out[0][0]
    assert "❌" in say(sb.reg_name, state, "🗓 My schedule").out[0][0]       # a menu button is not a name
    assert say(sb.reg_name, state, "  Sok   Dara ").out[0][0].startswith("2) ")
    assert "❌" in say(sb.reg_code, state, "SMP-1-001").out[0][0]
    assert say(sb.reg_code, state, "IT-77").out[0][0].startswith("3) ")
    say(sb.reg_gender, state, "👨 Male"); say(sb.reg_dob, state, "01/05/2006")
    say(sb.reg_phone, state, "012345678"); say(sb.reg_parent, state, "Sok A"); say(sb.reg_pphone, state, "099888777")
    say(sb.reg_address, state, "Phnom Penh")
    m = say(sb.reg_photo, state, "PHOTO")
    db.expire_all()
    assert (st.name, st.student_code, st.seat) == ("Sok Dara", "IT-77", "open") and st.registered_at is None
    assert m.out[-1][1].inline_keyboard[0][0].callback_data == "se:send"
    # send, then still correct the name while waiting
    press("se:send", state); db.expire_all()
    assert st.seat == "sent" and seats.waiting(db) == [st]
    fp = seats.fingerprint(st)
    press("se:name", state)
    m = say(sb.reg_name, state, "Sok Darith"); db.expire_all()
    assert st.name == "Sok Darith" and st.seat == "sent" and state.s is None and seats.fingerprint(st) != fp
    # half way through another correction the admin verifies: nothing changes any more
    press("se:name", state)
    assert seats.verify(db, st)
    say(sb.reg_name, state, "Other Name"); press("se:student_code", state)
    say(sb.reg_code, state, "ZZ-1")
    sb._save(2001, phone="000000000"); db.expire_all()
    assert (st.name, st.student_code, st.phone) == ("Sok Darith", "IT-77", "012345678") and ic.locked(st)
    assert any("🔒" in x for x in press("se:name", state).alerts if x)
    assert "🔒" in db.scalars(select(Outbox).where(Outbox.chat_id == 2001)).all()[-1].text


def test_change_button_edits_directly_before_verify(db, bot):
    _, (st, *_) = cards(db)
    claim(db, st, **FULL)
    c = press("ch:menu", State(), ob.change_cb)
    datas = [b.callback_data for r in c.message.out[0][1].inline_keyboard for b in r]
    assert "se:name" in datas and "se:send" in datas and not ic.pending(db, st)


def test_used_student_id_is_refused(db):
    _, (a, b, _) = cards(db)
    claim(db, a, **FULL); claim(db, b, tg=2002)
    assert seats.set_code(db, b, "it-77") == "code_used" and seats.set_code(db, b, "hello") == "code_bad"
    assert seats.set_code(db, b, "IT-78") == "ok"


def test_cannot_send_or_verify_an_empty_card(db):
    _, (a, b, _) = cards(db)
    assert not seats.verify(db, a)
    claim(db, a)
    assert not seats.send(db, a) and not seats.verify(db, a) and "name" in seats.missing(a)
    assert ("student", a) not in orc.verify_targets(db, "students")


def test_clear_frees_the_card_and_forgets_the_person(db):
    cid, (a, *_) = cards(db)
    claim(db, a, **FULL); old_id, no = a.id, a.seat_no
    e = db.scalar(select(TimetableEntry).where(TimetableEntry.class_id == cid, TimetableEntry.weekday == 0))
    t = db.get(Teacher, e.teacher_id); t.status = "approved"
    ta = att.check_in(db, t, class_id=cid, subject_id=e.subject_id, slot_id=e.slot_id, lat=11.5564, lng=104.9282, now=MON, sent_at=MON).record
    db.add(StudentAttendance(ta_id=ta.id, student_id=old_id, day=MON.date(), class_id=cid, updated_at=MON)); db.commit()
    new = seats.clear(db, a)
    assert (new.name, new.seat_no, new.telegram_id, new.phone) == ("Student 1", no, None, None) and new.invite_token
    assert not db.scalar(select(StudentAttendance).where(StudentAttendance.student_id.in_([old_id, new.id])))
    claim(db, new, **FULL); seats.verify(db, new)
    assert seats.clear(db, new) is None                                     # a verified student is not a card any more


# ------------------------------------------------------------------ dashboard
def test_web_create_print_verify_and_send_back(client):
    with client.S() as db:
        ids = db.scalars(select(ClassGroup.id)).all()[:2]
    r = client.post("/samples/create", data={f"n_{ids[0]}": "2", f"n_{ids[1]}": "3", "n_999": "4"}, follow_redirects=True)
    assert "5 sample student(s)" in r.text
    assert "Student 1" in client.get(f"/classes/{ids[0]}/qr").text or "bot has not started" in client.get(f"/classes/{ids[0]}/qr").text
    assert "free card" in client.get(f"/classes/{ids[0]}").text
    with client.S() as db:
        a, b = db.scalars(select(Student).where(Student.class_id == ids[0], Student.seat != "").order_by(Student.seat_no)).all()
        claim(db, a, **FULL); claim(db, b, tg=2002, **{**FULL, "student_code": "IT-78", "name": "Chan"})
        assert seats.send(db, a) and seats.send(db, b)
        aid, bid = a.id, b.id
    page = client.get("/samples").text
    picks = re.findall(r'name="pick" value="([^"]+)"', page)
    assert "Sok Dara" in page and len(picks) == 2
    assert "Waiting for you to verify" in client.get(f"/students/{aid}").text
    with client.S() as db:                                                  # b edits while the admin is looking
        db.get(Student, bid).phone = "011000000"; db.commit()
    r = client.post("/samples/verify", data={"pick": picks}, follow_redirects=True)
    assert "1 student(s) verified" in r.text and "1 changed" in r.text
    client.post(f"/samples/{bid}/back", data={"reason": "photo"})
    client.post(f"/samples/{ids[1]}/delete-free")
    with client.S() as db:
        assert db.get(Student, aid).seat == "" and db.get(Student, aid).verified_at
        assert db.get(Student, bid).seat == "open"
        assert not db.scalar(select(Student).where(Student.class_id == ids[1], Student.seat != ""))
    client.post(f"/samples/{bid}/clear")
    assert "Chan" not in client.get("/samples").text
    assert client.get("/verify").status_code == client.get("/classes").status_code == 200


# ------------------------------------------------------------------ verified by an admin = only admins can change it
def locked_student(db, **kw):
    st = Student(**{**dict(student_code="IMP-1", class_id=db.scalar(select(ClassGroup.id)), telegram_id=2001, name="Imported", lang="en",
                           phone="012345678"), **kw})
    db.add(st); db.commit()
    assert seats.verify(db, st)
    return st


def test_after_admin_verify_the_student_cannot_change_or_request(db, bot):
    st = locked_student(db)                                                 # imported student; most fields are empty
    sb._save(2001, address="PP", phone="000000000"); db.expire_all()
    assert st.address is None and st.phone == "012345678"                   # not even empty fields
    for data in ("ch:menu", "ch:f:phone", "ch:other"):
        c = press(data, State(), ob.change_cb)
        assert c.message.out == [] and "🔒" in c.alerts[0]
    c = press(f"vf:fix:s:{st.id}", State(), ob.verify_cb)                    # button of an older message
    assert c.message.out == [] and "🔒" in c.alerts[0]
    state = State(); asyncio.run(state.update_data(field="phone"))          # was typing while the admin verified
    m = say(ob.change_value, state, "011222333")
    assert "🔒" in m.out[0][0] and not ic.pending(db, st)
    state = State(); asyncio.run(state.update_data(kind="s", pid=st.id))
    assert "🔒" in say(ob.fix_text, state, "my name is wrong").out[0][0]
    with pytest.raises(PermissionError):
        ic.propose(db, st, "phone", "011222333")
    state = State(); m = say(sb.reg_begin, state, "📝")
    assert "🔒" in m.out[0][0] and state.s is None and sb.next_step(st) is None
    m = Msg("👤"); asyncio.run(sb.my_profile(m))
    assert "🔒" in m.out[0][0] and m.out[0][1] is None                      # no change button
    assert ("student", st) not in orc.verify_targets(db, "students", only_unverified=False)
    assert orc.report_fix(db, "s", st.id, 2001, "x") is None


def test_admin_edits_keep_the_lock_and_unlock_reopens(db, bot):
    st = locked_student(db)
    st.phone = "099000000"; db.commit()
    assert st.admin_locked and st.verified_at
    ssf.reset_qr(db, st); ssf.link(db, st.invite_token, 2005)               # new phone: still locked
    assert st.admin_locked
    assert seats.unlock(db, st) and not st.admin_locked and ic.propose(db, st, "phone", "011222333")
    _, (card, *_) = cards(db)
    claim(db, card, tg=2009, **FULL); seats.verify(db, card)
    card.locked_at = None; db.commit()                                      # verified by v3.6.0, before locked_at existed
    assert card.admin_locked and seats.unlock(db, card) and card.seat == "open"


def test_reset_qr_does_not_turn_a_student_into_a_free_card(db):
    cid, (a, *_) = cards(db)
    claim(db, a, **FULL); seats.send(db, a); ssf.reset_qr(db, a)            # lost phone before the admin verified
    n = rollover.active_counts(db)[cid]
    assert seats.delete_free(db, cid) == 2 and db.get(Student, a.id) and rollover.active_counts(db)[cid] == n
    assert seats.waiting(db) == [a] and seats.verify(db, a)


def test_web_lock_unlock_and_bulk(client):
    with client.S() as db:
        st = Student(student_code="W1", name="Web One", class_id=1, telegram_id=2001)
        db.add_all([st, Student(student_code="W2", name="Web Two", class_id=1)]); db.commit()
        sid, two = st.id, db.scalar(select(Student.id).where(Student.student_code == "W2"))
    page = client.get(f"/students/{sid}").text
    fp = re.search(r'name="fp" value="(\w+)"', page).group(1)
    client.post(f"/students/{sid}/lock", data={"fp": "old"})
    with client.S() as db:
        assert not db.get(Student, sid).admin_locked                        # page was out of date
    client.post(f"/students/{sid}/lock", data={"fp": fp})
    page = client.get(f"/students/{sid}").text
    assert "Verified by an admin" in page and "Send info to verify" not in page
    client.post(f"/students/{sid}", data=dict(student_code="W1", name="Web 1st", class_id=1))   # admins still can
    with client.S() as db:
        assert db.get(Student, sid).name == "Web 1st" and db.get(Student, sid).admin_locked
    client.post(f"/students/{sid}/lock", data={"unlock": "1"})
    client.post("/classes/1/students/bulk", data={"sid": [sid, two], "action": "lock"})
    with client.S() as db:
        assert db.get(Student, sid).admin_locked and db.get(Student, two).admin_locked
    assert client.get("/classes/1").text.count("🔒 verified") == 2
    client.post("/classes/1/students/bulk", data={"sid": [two], "action": "unlock"})
    with client.S() as db:
        assert not db.get(Student, two).admin_locked
