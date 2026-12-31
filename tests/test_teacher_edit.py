"""Teachers change their own information and classes: only while the admin allows it and before the admin verifies them."""
import asyncio
import re
from datetime import datetime
from types import SimpleNamespace as NS

import pytest
from aiogram.dispatcher.event.bases import SkipHandler
from sqlalchemy import delete, select
from sqlalchemy.orm import sessionmaker

from app.bot import main as bm, teacher_edit as te
from app.models import AuditLog, ClassGroup, Faculty, Outbox, SessionSlot, Subject, Teacher, TimetableEntry
from app.services import profiles, sessions as ss, teacher_self as ts
from tests.test_info_change import Msg as _Msg, State
from tests.test_web import client  # noqa: F401  (fixture)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
WED = datetime(2026, 12, 9, 6, 0)


class Msg(_Msg):
    async def edit_text(self, text, reply_markup=None): self.out.append((text, reply_markup))


@pytest.fixture()
def w(db, monkeypatch, tmp_path):
    """Teacher A (tg 9) with one Monday lesson, teacher B of the same faculty, editing open."""
    monkeypatch.setattr(profiles, "PHOTO_DIR", tmp_path / "photos")
    S = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(te, "SessionLocal", S); monkeypatch.setattr(bm, "SessionLocal", S)
    clock = [WED]
    monkeypatch.setattr(ss, "now_local", lambda: clock[0])
    fid = db.scalar(select(Faculty.id))
    a, b = db.scalars(select(Teacher).where(Teacher.faculty_id == fid)).all()[:2]
    a.status = b.status = "approved"
    a.telegram_id, a.lang, a.name = 9, "en", "Teacher Alpha"
    b.name = "Teacher Beta"
    db.execute(delete(TimetableEntry))
    c1 = db.scalar(select(ClassGroup).where(ClassGroup.faculty_id == fid))
    c2 = ClassGroup(faculty_id=fid, name="Group B", year=c1.year)
    other = db.scalar(select(ClassGroup).where(ClassGroup.faculty_id != fid))
    db.add(c2)
    slots = db.scalars(select(SessionSlot).where(SessionSlot.shift == "morning").order_by(SessionSlot.number)).all()
    sub = db.scalar(select(Subject).where(Subject.faculty_id == fid))
    db.flush()
    e = TimetableEntry(weekday=0, slot_id=slots[0].id, class_id=c1.id, subject_id=sub.id, teacher_id=a.id, room="A1")
    db.add(e); db.commit()
    ts.set_open(db, True)
    return NS(db=db, a=a, b=b, c1=c1, c2=c2, other=other, slots=slots, sub=sub, e=e, clock=clock)


def press(data, state=None, uid=9):
    c = NS(data=data, from_user=NS(id=uid), message=Msg("x", uid), alerts=[])
    async def answer(text=None, **k): c.alerts.append(text)
    c.answer = answer
    asyncio.run(te.edit_cb(c, state or State()))
    c.datas = [b.callback_data for t, kb in c.message.out if kb is not None and hasattr(kb, "inline_keyboard")
               for r in kb.inline_keyboard for b in r]
    c.texts = [b.text for t, kb in c.message.out if kb is not None and hasattr(kb, "inline_keyboard") for r in kb.inline_keyboard for b in r]
    return c


def send(state, text):
    m = Msg(text, 9)
    asyncio.run(te.got_value(m, state))
    return m


# ------------------------------------------------------------------ who may edit
def test_closed_is_the_default_and_blocks_everything(db):
    assert not ts.is_open(db)


def test_switch_and_verify_stop_editing(w):
    db, a = w.db, w.a
    assert ts.why_not(db, a) is None and len(te.buttons(db, a)) == 2
    for stop, key in ((lambda: ts.set_open(db, False), "te_closed"), (lambda: ts.verify(db, a), "adm_locked")):
        ts.set_open(db, True); stop()
        assert ts.why_not(db, a) == key and te.buttons(db, a) == []
        assert not ts.set_field(db, a, "name", "New Name")
        assert ts.save_entry(db, a, 0, 1, w.slots[0].id, w.c1.id, w.sub.id)[0] == key and ts.remove_entry(db, a, w.e.id) == key
        for data in ("te:i", "te:f:name", "te:l", "te:w:0:-:-:-:-", f"te:R:{w.e.id}"):
            c = press(data)
            assert c.message.out == [] and "🔒" in c.alerts[0]
    assert db.get(TimetableEntry, w.e.id) and a.name == "Teacher Alpha"
    a.phone = "011999888"; db.commit()                                      # an admin edits: still verified
    assert a.admin_locked and a.verified_at
    assert ts.unlock(db, a) and ts.why_not(db, a) == None                   # noqa: E711
    a.status = "pending"
    assert ts.why_not(db, a) == "not_approved"


def test_closing_while_typing(w):
    state = State(); press("te:f:name", state)
    ts.set_open(w.db, False)
    m = send(state, "Sok Dara"); w.db.expire_all()
    assert "🔒" in m.out[0][0] and w.a.name == "Teacher Alpha" and state.s is None


# ------------------------------------------------------------------ information
def test_edit_information(w):
    state = State(); press("te:f:name", state)
    assert state.s == te.TeachS.value
    assert "❌" in send(state, "123").out[0][0] and state.s == te.TeachS.value
    send(state, "Sok Dara")
    for f, text in (("dob", "31/05/1985"), ("email", "a@b.org"), ("degree", "Master 2"), ("gender", "👨 Male"), ("phone", "012 345 678")):
        press(f"te:f:{f}", state); send(state, text)
    w.db.expire_all(); a = w.a
    assert (a.name, a.email, a.degree, a.gender, a.phone) == ("Sok Dara", "a@b.org", "Master 2", "male", "012345678")
    assert a.dob.year == 1985 and a.edited_at
    logs = [x.detail for x in w.db.scalars(select(AuditLog).where(AuditLog.actor.like("teacher:%")))]
    assert "name: Teacher Alpha -> Sok Dara" in logs
    assert press("te:f:role").message.out == [] and a.role == "teacher"      # not a field teachers may touch


def test_menu_button_leaves_the_question(w):
    assert te._menu(Msg("📚 My classes")) or te._menu(Msg(bm.tr("en", "b_classes")))
    assert te._menu(Msg("/start")) and te._menu(Msg("✖ Cancel")) and not te._menu(Msg("Sok Dara")) and not te._menu(Msg("👨 Male"))
    state = State(); press("te:f:name", state)
    with pytest.raises(SkipHandler):
        asyncio.run(te.leave_edit(Msg("/start", 9), state))
    assert state.s is None


# ------------------------------------------------------------------ classes
def test_add_a_class_step_by_step(w):
    s2 = w.slots[1].id
    assert len([d for d in press("te:w:0:-:-:-:-").datas if d.startswith("te:w:0:")]) == 7
    assert f"te:w:0:0:{s2}:-:-" in press("te:w:0:0:-:-:-").datas
    c = press(f"te:w:0:0:{s2}:-:-")
    assert f"te:w:0:0:{s2}:{w.c2.id}:-" in c.datas and f"te:w:0:0:{s2}:{w.other.id}:-" not in c.datas
    assert f"te:w:0:0:{s2}:f{w.other.faculty_id}:-" in press(f"te:w:0:0:{s2}:f:-").datas        # other department
    assert f"te:w:0:0:{s2}:{w.other.id}:-" in press(f"te:w:0:0:{s2}:f{w.other.faculty_id}:-").datas
    assert f"te:w:0:0:{s2}:{w.c2.id}:{w.sub.id}" in press(f"te:w:0:0:{s2}:{w.c2.id}:a").datas
    c = press(f"te:w:0:0:{s2}:{w.c2.id}:{w.sub.id}")
    assert "✅" in c.alerts[0] and len(ts.entries(w.db, w.a)) == 2
    assert all(len(d.encode()) <= 64 for d in c.datas)


def test_change_class_time_and_remove(w):
    e, eid = w.e, w.e.id
    c = press(f"te:e:{eid}")
    assert any(d.startswith(f"te:w:{eid}:0:{w.slots[0].id}:-") for d in c.datas)
    press(f"te:w:{eid}:0:{w.slots[0].id}:{w.c2.id}:{w.sub.id}"); w.db.expire_all()
    assert e.class_id == w.c2.id and e.room == "A1"
    w.db.add(TimetableEntry(weekday=1, slot_id=w.slots[0].id, class_id=w.c1.id, subject_id=w.sub.id, teacher_id=w.b.id, room="A1")); w.db.commit()
    press(f"te:w:{eid}:1:{w.slots[0].id}:{w.c2.id}:{w.sub.id}"); w.db.expire_all()
    assert e.weekday == 1 and e.room is None                                # B has room A1 then
    press(f"te:r:{eid}"); assert w.db.get(TimetableEntry, eid)              # asks first
    press(f"te:R:{eid}"); w.db.expire_all()
    assert not w.db.get(TimetableEntry, eid)
    assert "❌" in press(f"te:R:{eid}").alerts[0]                            # old message pressed again


def test_conflicts_are_refused(w):
    db, a, s1, s2 = w.db, w.a, w.slots[0].id, w.slots[1].id
    db.add(TimetableEntry(weekday=0, slot_id=s2, class_id=w.c1.id, subject_id=w.sub.id, teacher_id=w.b.id)); db.commit()
    assert ts.save_entry(db, a, 0, 0, s2, w.c1.id, w.sub.id) == ("te_taken", "Teacher Beta")
    c = press(f"te:w:0:0:{s2}:{w.c1.id}:{w.sub.id}")
    assert "Teacher Beta" in c.alerts[0]
    assert any(x.startswith("⛔") for x in press(f"te:w:0:0:{s2}:-:-").texts)
    sub2 = Subject(faculty_id=a.faculty_id, name="Another", year=0); db.add(sub2); db.commit()
    assert ts.save_entry(db, a, 0, 0, s1, w.c2.id, sub2.id)[0] == "te_busy"
    b_entry = db.scalar(select(TimetableEntry).where(TimetableEntry.teacher_id == w.b.id))
    assert ts.remove_entry(db, a, b_entry.id) == "te_bad" and ts.save_entry(db, a, b_entry.id, 2, s1, w.c1.id, w.sub.id)[0] == "te_bad"
    foreign = db.scalar(select(Subject).where(Subject.faculty_id == w.other.faculty_id))
    assert ts.save_entry(db, a, 0, 2, s1, w.c1.id, foreign.id)[0] == "te_bad"
    wk = ClassGroup(faculty_id=a.faculty_id, name="WE", year=1, shift="weekend"); db.add(wk); db.commit()
    assert ts.save_entry(db, a, 0, 2, s1, wk.id, w.sub.id)[0] == "te_bad"
    assert "❌" in press("te:w:0:0:9999:-:-").alerts[0] and "❌" in press("te:w:0:x:1:1:1").alerts[0]


def test_joint_class_moves_and_changes_subject_together(w):
    """One lesson for two classes: same subject, same room."""
    db, a, s1, s2 = w.db, w.a, w.slots[0].id, w.slots[1].id
    assert ts.save_entry(db, a, 0, 0, s1, w.c2.id, w.sub.id)[0] == "ok"      # add a class to the Monday lesson
    x = db.scalar(select(TimetableEntry).where(TimetableEntry.class_id == w.c2.id))
    assert x.room == "A1" and ts.joint(db, a, w.e) == [x] and "Group B" in te.entry_view(db, a, w.e)[0]
    assert ts.save_entry(db, a, w.e.id, 0, s1, w.c1.id, w.sub.id)[0] == "ok"  # unchanged is fine
    sub2 = Subject(faculty_id=a.faculty_id, name="Another", year=0); db.add(sub2); db.commit()
    assert ts.save_entry(db, a, w.e.id, 0, s1, w.c1.id, sub2.id)[0] == "ok"
    assert x.subject_id == w.e.subject_id == sub2.id
    db.add(TimetableEntry(weekday=2, slot_id=s2, class_id=w.c2.id, subject_id=w.sub.id, teacher_id=w.b.id)); db.commit()
    assert ts.save_entry(db, a, w.e.id, 2, s2, w.c1.id, sub2.id) == ("te_taken", "Teacher Beta")   # the partner is not free
    assert (w.e.weekday, x.weekday) == (0, 0)
    assert ts.save_entry(db, a, w.e.id, 3, s2, w.c1.id, sub2.id)[0] == "ok"
    assert (w.e.weekday, x.weekday, x.slot_id, x.room) == (3, 3, s2, "A1")
    # a partner in another department needs a subject with the same name there
    o = w.other; os = Subject(faculty_id=o.faculty_id, name="another ", year=0); db.add(os); db.commit()
    assert ts.save_entry(db, a, 0, 3, s2, o.id, os.id)[0] == "ok"
    assert ts.save_entry(db, a, w.e.id, 3, s2, w.c1.id, w.sub.id)[0] == "te_bad" and w.e.subject_id == sub2.id
    assert ts.remove_entry(db, a, x.id) == "ok" and db.get(TimetableEntry, w.e.id)


def test_a_class_that_started_today_cannot_be_moved_away(w):
    w.clock[0] = datetime(2026, 12, 7, 7, 5)                                # Monday, lesson began at 07:00
    assert ts.remove_entry(w.db, w.a, w.e.id) == "te_started"
    assert ts.save_entry(w.db, w.a, w.e.id, 3, w.slots[0].id, w.c1.id, w.sub.id)[0] == "te_started"
    w.clock[0] = datetime(2026, 12, 7, 6, 0)
    assert ts.remove_entry(w.db, w.a, w.e.id) == "ok"


def test_photo_button_follows_the_switch(w):
    def ask():
        c = NS(data="prof:photo", from_user=NS(id=9), message=Msg("x", 9), alerts=[])
        async def answer(text=None, **k): c.alerts.append(text)
        c.answer = answer
        asyncio.run(bm.prof_photo_ask(c, State()))
        return c
    assert ask().message.out
    ts.set_open(w.db, False)
    assert not ask().message.out
    m = Msg("👤", 9); m.message = m; asyncio.run(bm.my_profile(m))
    assert "🔒" in m.out[0][0] and len(m.out[0][1].inline_keyboard) == 1     # only Close


# ------------------------------------------------------------------ dashboard
def test_web_switch_verify_and_unlock(client):
    with client.S() as db:
        a, b = db.scalars(select(Teacher)).all()[:2]
        a.status = b.status = "approved"; a.telegram_id, a.lang = 9, "en"; db.commit()
        aid, bid = a.id, b.id
    page = client.get("/verify/teachers").text
    assert "Closed: teachers cannot edit" in page
    client.post("/verify/teachers/switch", data={"open": "1", "tell": "1"})
    page = client.get("/verify/teachers").text
    picks = {p.split(":")[0]: p for p in re.findall(r'name="pick" value="([^"]+)"', page)}
    assert "Open: teachers can edit" in page and {str(aid), str(bid)} <= set(picks)
    with client.S() as db:
        assert len(db.scalars(select(Outbox).where(Outbox.chat_id == 9)).all()) == 1
        e = db.scalar(select(TimetableEntry).where(TimetableEntry.teacher_id == bid))
        assert ts.remove_entry(db, db.get(Teacher, bid), e.id, now=datetime(2026, 12, 6, 1)) == "ok"   # b changes meanwhile
    r = client.post("/verify/teachers/verify", data={"pick": list(picks.values())}, follow_redirects=True)
    assert "1 changed something" in r.text
    with client.S() as db:
        assert db.get(Teacher, aid).admin_locked and not db.get(Teacher, bid).admin_locked
    assert "Verified by an admin" in client.get(f"/teachers/{aid}").text
    fp = re.search(r'name="fp" value="(\w+)"', client.get(f"/teachers/{bid}").text).group(1)
    client.post(f"/teachers/{bid}/lock", data={"fp": fp}); client.post(f"/teachers/{aid}/lock", data={"unlock": "1"})
    client.post("/verify/teachers/switch", data={"open": ""})
    with client.S() as db:
        assert db.get(Teacher, bid).admin_locked and not db.get(Teacher, aid).admin_locked and not ts.is_open(db)
    assert client.get("/teachers").status_code == client.get("/verify").status_code == client.get("/settings").status_code == 200
