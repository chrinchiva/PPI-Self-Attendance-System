"""Telegram bot (aiogram 3). Run: python -m app.bot.main"""
import asyncio
import logging
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (Message, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove,
                           InlineKeyboardMarkup, InlineKeyboardButton, ErrorEvent)
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select
from ..config import config
from ..db import SessionLocal, init_db
from ..logging_setup import setup as setup_logging
from ..models import (Teacher, SessionSlot, ClassGroup, Subject, TeacherAttendance, Student, SessionSurvey,
                      LeaveRequest, Campus, TimetableEntry)
from ..seed import seed
from ..services import report_auto, report_daily, profiles, schedule_view as sv, teacher_self, testmode
from ..services import (attendance as att, sessions as ss, studentatt as sa, leave, reminders, settings as cfgs, backup)
from .i18n import tr, all_langs
from .student import srouter
from . import teacher_edit
from datetime import timezone

router = Router()
log = logging.getLogger("ppi.bot")
PAGE = 8


class Reg(StatesGroup):
    phone = State()
    code = State()


class Flow(StatesGroup):
    wait_loc_in = State()
    wait_loc_out = State()


class LeaveS(StatesGroup):
    reason = State()


class ProfS(StatesGroup):
    photo = State()


# ------------------------------------------------------------------ helpers
def get_teacher(db, tg_id: int) -> Teacher | None:
    return db.scalar(select(Teacher).where(Teacher.telegram_id == tg_id))


def is_admin(t: Teacher) -> bool:
    return t.role in ("admin", "superadmin")


def btn(text, data):
    return InlineKeyboardButton(text=text[:60], callback_data=data)


def ikb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_kb(lang: str) -> ReplyKeyboardMarkup:
    b = lambda k: KeyboardButton(text=tr(lang, k))
    return ReplyKeyboardMarkup(keyboard=[[b("b_classes")], [b("b_start"), b("b_end")], [b("b_sa"), b("b_leave")],
                                         [b("b_schedule"), b("b_profile")], [b("b_today"), b("b_history")],
                                         [b("b_events"), b("b_settings")]], resize_keyboard=True)


def loc_kb(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=tr(lang, "send_loc"), request_location=True)],
                                         [KeyboardButton(text=tr(lang, "b_cancel"))]], resize_keyboard=True)


def rec_label(db, r: TeacherAttendance) -> str:
    """Label of a recorded session; double periods show 'Morning 1+2 · 07:00-10:00'."""
    cls, sub = db.get(ClassGroup, r.class_id), db.get(Subject, r.subject_id)
    return f"{r.slots_label} · {cls.name if cls else '?'} · {sub.name if sub else '?'}"


def label_of(db, slot, cls, sub) -> str:
    return f"{slot.label} · {cls.name if cls else '?'} · {sub.name if sub else '?'}"


async def safe_edit(msg: Message, text: str, markup=None):
    try:
        await msg.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:  # "message is not modified" etc. is harmless
        if "not modified" not in str(e):
            log.warning("edit failed: %s", e)


async def need_ok(m: Message | CallbackQuery, db) -> Teacher | None:
    t = get_teacher(db, m.from_user.id)
    msg = m if isinstance(m, Message) else m.message
    if not t:
        await msg.answer("/start")
        return None
    if t.status != "approved":
        await msg.answer(tr(t.lang, "not_approved"))
        return None
    return t


# ------------------------------------------------------------------ registration
@router.message(CommandStart(deep_link=True))
async def start_invite(m: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    with SessionLocal() as db:
        existing = get_teacher(db, m.from_user.id)
        t = db.scalar(select(Teacher).where(Teacher.invite_token == (command.args or "").strip())) if command.args else None
        if existing and (not t or existing.id == t.id):
            return await show_start(m, existing, db)
        if not t:
            return await m.answer(tr("km", "invite_bad") + "\n" + tr("en", "invite_bad"))
        if existing:
            return await m.answer(tr(existing.lang, "invite_taken"))
        rules = cfgs.get_rules(db)
        t.telegram_id, t.invite_token = m.from_user.id, None  # single-use link
        t.status = "approved" if rules.auto_approve_invited else "pending"
        db.commit()
        key = "invite_ok" if t.status == "approved" else "invite_pending"
        await m.answer(tr(t.lang, key, name=t.name), reply_markup=menu_kb(t.lang))
        if t.status == "approved":
            await send_today(m, t, db)


async def show_start(m: Message, t: Teacher, db):
    if t.status != "approved":
        return await m.answer(tr(t.lang, "not_approved"), reply_markup=menu_kb(t.lang))
    await m.answer(tr(t.lang, "menu"), reply_markup=menu_kb(t.lang))
    await send_today(m, t, db)


@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    with SessionLocal() as db:
        t = get_teacher(db, m.from_user.id)
        if t:
            return await show_start(m, t, db)
    kb = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=tr("km", "share_phone") + " / " + tr("en", "share_phone"),
                                                       request_contact=True)]], resize_keyboard=True)
    await state.set_state(Reg.phone)
    await m.answer(tr("km", "welcome") + "\n\n" + tr("en", "welcome"), reply_markup=kb)


@router.message(Reg.phone, F.contact)
async def reg_phone(m: Message, state: FSMContext):
    if m.contact.user_id != m.from_user.id:
        return await m.answer("Please share your OWN contact.")
    await state.update_data(phone=m.contact.phone_number)
    await state.set_state(Reg.code)
    await m.answer(tr("km", "ask_code") + "\n" + tr("en", "ask_code"), reply_markup=ReplyKeyboardRemove())


@router.message(Reg.code, F.text)
async def reg_code(m: Message, state: FSMContext):
    data = await state.get_data()
    with SessionLocal() as db:
        t = db.scalar(select(Teacher).where(Teacher.teacher_code == m.text.strip()))
        if not t or t.telegram_id:
            return await m.answer(tr("km", "bad_code") + "\n" + tr("en", "bad_code"))
        t.telegram_id, t.phone, t.status = m.from_user.id, data.get("phone"), "pending"
        db.commit()
        lang = t.lang
    await state.clear()
    await m.answer(tr(lang, "pending"), reply_markup=menu_kb(lang))


# ------------------------------------------------------------------ cancel / generic
@router.message(F.text.in_(all_langs("b_cancel")))
async def cancel_text(m: Message, state: FSMContext):
    await state.clear()
    with SessionLocal() as db:
        t = get_teacher(db, m.from_user.id)
        lang = t.lang if t else "km"
    await m.answer(tr(lang, "cancelled"), reply_markup=menu_kb(lang) if t else ReplyKeyboardRemove())


@router.message(Command("cancel"))
async def cancel_cmd(m: Message, state: FSMContext):
    await cancel_text(m, state)


@router.callback_query(F.data == "x")
async def close_cb(c: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await c.message.delete()
    except TelegramBadRequest:
        pass
    await c.answer()


@router.callback_query(F.data == "noop")
async def noop(c: CallbackQuery):
    await c.answer()


# ------------------------------------------------------------------ today's classes (the "pop" buttons)
STATE_ICON = {"open": "🟢", "now": "👉", "early": "⚪", "late": "⛔", "over": "⛔", "done": "✅"}


def today_items(db, t: Teacher, now: datetime) -> list[dict]:
    """Today's classes in time order; a double period is one item. state: see STATE_ICON."""
    recs = ss.records_by_slot(db, t.id, now.date())  # double periods cover 2 slots
    rules, testing = cfgs.get_rules(db), testmode.active(db, now)
    items, shown = [], set()
    for e, slot in ss.todays_entries(db, t.id, now.date()):
        r = recs.get(slot.id)
        if r is not None and r.id in shown:
            continue
        prev = items[-1] if items else None
        # not started yet: merge a double period into one button (one scan)
        if (r is None and prev and rules.double_period and prev["r"] is None and prev["e"].class_id == e.class_id
                and prev["e"].subject_id == e.subject_id and prev["last"].shift == slot.shift
                and prev["last"].number + 1 == slot.number):
            prev["last"] = slot
            continue
        if r is not None:
            shown.add(r.id)
        items.append({"e": e, "slot": slot, "last": slot, "r": r})
    for i in items:
        cls, sub = db.get(ClassGroup, i["e"].class_id), db.get(Subject, i["e"].subject_id)
        names = f"{cls.name if cls else '?'} · {sub.name if sub else '?'}"
        first, last, r = i["slot"], i["last"], i["r"]
        if r is not None:
            i["state"] = "open" if r.status == "open" else "done"
            i["label"], i["data"] = f"{r.slots_label} · {names}", f"tact:{r.id}"
            continue
        i["state"] = "now" if testing else ss.start_state(first, last, now, rules.early_in_min, rules.max_late_min)
        i["label"] = label_of(db, first, cls, sub) if first is last else \
            f"{first.shift.title()} {first.number}+{last.number} · {first.start:%H:%M}-{last.end:%H:%M} · {names}"
        i["data"] = f"ses:{first.id}:{i['e'].class_id}:{i['e'].subject_id}"
        i["opens"] = ss.early_until(first, now, rules.early_in_min)
    return items


def today_view(db, t: Teacher, show_all: bool = False):
    """Default: only what matters now (👉 can start, 🟢 teaching, ⛔ missed but still running). show_all: the whole day."""
    now = ss.now_local()
    lang = t.lang
    reason = ss.no_class_reason(db, now.date(), t.faculty_id)
    if reason and not testmode.active(db, now):
        return tr(lang, "holiday_r", r=reason), ikb([[btn(tr(lang, "b_close"), "x")]])
    if t.id in leave.on_leave_ids(db, now.date()):
        return tr(lang, "on_leave"), ikb([[btn(tr(lang, "b_close"), "x")]])
    items = today_items(db, t, now)
    if not items:
        return tr(lang, "no_classes"), ikb([[btn(tr(lang, "b_close"), "x")]])
    current = [i for i in items if i["state"] in ("open", "now", "late")]
    day = f"{now:%a %d %b}"
    if show_all:
        text = tr(lang, "today_title", d=day)
    elif current:
        text = tr(lang, "now_title", d=day)
    else:
        nxt = next((i for i in items if i["state"] == "early"), None)
        text = tr(lang, "now_next", label=nxt["label"], t=f"{nxt['opens']:%H:%M}") if nxt else tr(lang, "now_none")
    rows = [[btn(f"{STATE_ICON[i['state']]} {i['label']}", i["data"])] for i in (items if show_all else current)]
    if show_all and len(current) < len(items):
        rows.append([btn(tr(lang, "b_hide_other"), "today")])
    elif len(current) < len(items):
        rows.append([btn(tr(lang, "b_view_all", n=len(items)), "today:all")])
    rows.append([btn(tr(lang, "b_refresh"), "today:all" if show_all else "today"), btn(tr(lang, "b_close"), "x")])
    return text, ikb(rows)


def early_text(db, lang: str, slot: SessionSlot) -> str | None:
    """Message when this session cannot be started yet, else None."""
    now = ss.now_local()
    opens = None if testmode.active(db, now) else ss.early_until(slot, now, cfgs.get_rules(db).early_in_min)
    return tr(lang, "too_early", s=f"{slot.start:%H:%M}", t=f"{opens:%H:%M}") if opens else None


async def send_today(m: Message, t: Teacher, db):
    text, kb = today_view(db, t)
    await m.answer(text, reply_markup=kb)


@router.message(F.text.in_(all_langs("b_classes")))
async def classes_btn(m: Message):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if t:
            await send_today(m, t, db)


@router.callback_query(F.data.in_({"today", "today:all"}))
async def today_cb(c: CallbackQuery):
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        if t and t.status == "approved":
            text, kb = today_view(db, t, show_all=c.data == "today:all")
            await safe_edit(c.message, text, kb)
    await c.answer()


# ------------------------------------------------------------------ manual start (when not in timetable)
@router.message(F.text.in_(all_langs("b_start")))
async def start_teaching(m: Message):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if not t:
            return
        if ss.todays_entries(db, t.id, ss.now_local().date()) and not testmode.active(db):
            return await send_today(m, t, db)
        wkend = ss.now_local().weekday() in ss.WEEKEND_DAYS
        rows = [[btn(s.label, f"slot:{s.id}")] for s in db.scalars(select(SessionSlot).order_by(SessionSlot.start))
                if wkend or s.shift != "weekend"]  # weekend sessions only on Sat/Sun
        if not rows:
            return await m.answer(tr(t.lang, "no_sessions"))
        rows.append([btn(tr(t.lang, "b_close"), "x")])
        await m.answer(tr(t.lang, "pick_session"), reply_markup=ikb(rows))


@router.callback_query(F.data.startswith("slot:"))
async def pick_class(c: CallbackQuery):
    slot_id = int(c.data.split(":")[1])
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        if not t:
            return await c.answer("/start", show_alert=True)
        slot = db.get(SessionSlot, slot_id)
        early = early_text(db, t.lang, slot) if slot else None
        if early:
            return await c.answer(early, show_alert=True)
        q = select(ClassGroup).where(ClassGroup.active.is_(True)).order_by(ClassGroup.faculty_id, ClassGroup.year, ClassGroup.name)
        mine = db.scalars(q.where(ClassGroup.faculty_id == t.faculty_id)).all()
        if not mine and testmode.active(db):  # testing before the faculty's classes exist: offer every class
            mine = db.scalars(q).all()
        rows = [[btn(f"Y{k.year} · {k.name}" if k.faculty_id == t.faculty_id else f"{k.faculty.name_en} · Y{k.year} · {k.name}",
                     f"cls:{slot_id}:{k.id}")] for k in mine[:40]]
        rows.append([btn(tr(t.lang, "b_close"), "x")])
        await safe_edit(c.message, tr(t.lang, "pick_class"), ikb(rows))
    await c.answer()


@router.callback_query(F.data.startswith("cls:"))
async def pick_subject(c: CallbackQuery):
    _, slot_id, cls_id = c.data.split(":")
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        cls = db.get(ClassGroup, int(cls_id))
        if not t:
            return await c.answer("/start", show_alert=True)
        fac = cls.faculty_id if cls else t.faculty_id
        subs = db.scalars(select(Subject).where(Subject.faculty_id == fac, Subject.year.in_([0, cls.year if cls else 0]))).all()
        if not subs and testmode.active(db):
            subs = db.scalars(select(Subject).order_by(Subject.faculty_id, Subject.name)).all()
        rows = [[btn(s.name, f"ses:{slot_id}:{cls_id}:{s.id}")] for s in subs[:40]]
        rows.append([btn(tr(t.lang, "b_close"), "x")])
        await safe_edit(c.message, tr(t.lang, "pick_subject"), ikb(rows))
    await c.answer()


@router.callback_query(F.data.startswith("ses:"))
async def chosen(c: CallbackQuery, state: FSMContext):
    _, slot_id, cls_id, sub_id = c.data.split(":")
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        if not t or t.status != "approved":
            return await c.answer(tr("en", "not_approved"), show_alert=True)
        slot, cls, sub = db.get(SessionSlot, int(slot_id)), db.get(ClassGroup, int(cls_id)), db.get(Subject, int(sub_id))
        if not slot:
            return await c.answer(tr(t.lang, "bad_slot"), show_alert=True)
        early = early_text(db, t.lang, slot)
        if early:  # tell them now, before asking for the location
            return await c.answer(early, show_alert=True)
        label, lang = label_of(db, slot, cls, sub), t.lang
    await state.set_state(Flow.wait_loc_in)
    await state.update_data(slot_id=int(slot_id), class_id=int(cls_id), subject_id=int(sub_id))
    await safe_edit(c.message, f"▶️ {label}")
    await c.message.answer(tr(lang, "confirm_start", label=label), reply_markup=loc_kb(lang))
    await c.answer()


def _loc_meta(m: Message):
    sent = datetime.fromtimestamp(m.date.timestamp(), config.tz).replace(tzinfo=None)
    return m.location.latitude, m.location.longitude, m.location.horizontal_accuracy, sent, bool(m.forward_origin)


@router.message(Flow.wait_loc_in, F.location)
async def got_loc_in(m: Message, state: FSMContext):
    d = await state.get_data()
    lat, lng, acc, sent, fwd = _loc_meta(m)
    with SessionLocal() as db:
        t = get_teacher(db, m.from_user.id)
        r = att.check_in(db, t, class_id=d["class_id"], subject_id=d["subject_id"], slot_id=d["slot_id"],
                         lat=lat, lng=lng, accuracy=acc, sent_at=sent, forwarded=fwd)
        lang = t.lang
        ta_id = r.record.id if r.record else None
        alerts = _boss_alerts(db, t, r, d)
    await state.clear()
    await m.answer(_fmt(lang, r), reply_markup=menu_kb(lang))
    for tg_id, text in alerts:
        try:
            await m.bot.send_message(tg_id, text)
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            log.info("late alert not delivered to %s: %s", tg_id, e)
    if r.ok:
        await m.answer(tr(lang, "teach_actions", label="✅"), reply_markup=ikb([
            [btn(tr(lang, "b_do_sa"), f"sa:o:{ta_id}:0")], [btn(tr(lang, "b_classes"), "today")]]))


@router.message(F.location)
async def stray_location(m: Message):  # location sent without an active flow
    with SessionLocal() as db:
        t = get_teacher(db, m.from_user.id)
        await m.answer(tr(t.lang if t else "km", "b_start") + " / " + tr(t.lang if t else "km", "b_end"))


# ------------------------------------------------------------------ end teaching
async def ask_end(msg: Message, state: FSMContext, lang: str):
    await state.set_state(Flow.wait_loc_out)
    await msg.answer(tr(lang, "ask_loc"), reply_markup=loc_kb(lang))


@router.message(F.text.in_(all_langs("b_end")))
async def end_teaching(m: Message, state: FSMContext):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if not t:
            return
        has = db.scalar(select(TeacherAttendance).where(TeacherAttendance.teacher_id == t.id, TeacherAttendance.status == "open"))
        lang = t.lang
    if not has:
        return await m.answer(tr(lang, "no_open"))
    await ask_end(m, state, lang)


@router.callback_query(F.data.startswith("end:"))
async def end_cb(c: CallbackQuery, state: FSMContext):
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        lang = t.lang if t else "km"
    await ask_end(c.message, state, lang)
    await c.answer()


@router.message(Flow.wait_loc_out, F.location)
async def got_loc_out(m: Message, state: FSMContext):
    lat, lng, acc, sent, fwd = _loc_meta(m)
    with SessionLocal() as db:
        t = get_teacher(db, m.from_user.id)
        r = att.check_out(db, t, lat=lat, lng=lng, accuracy=acc, sent_at=sent, forwarded=fwd)
        lang, ta_id = t.lang, (r.record.id if r.record else None)
    await state.clear()
    await m.answer(_fmt(lang, r), reply_markup=menu_kb(lang))
    if r.ok:
        await m.answer(tr(lang, "sa_pick"), reply_markup=ikb([[btn(tr(lang, "b_do_sa"), f"sa:o:{ta_id}:0")]]))


def _boss_alerts(db, t: Teacher, r: att.Result, d: dict) -> list[tuple[int, str]]:
    """Messages for the faculty head + admins when a teacher checks in late or is blocked as too late."""
    if not cfgs.get_rules(db).notify_late or r.code not in ("checked_in", "too_late"):
        return []
    slot, cls, sub = db.get(SessionSlot, d["slot_id"]), db.get(ClassGroup, d["class_id"]), db.get(Subject, d["subject_id"])
    label = label_of(db, slot, cls, sub)
    if r.code == "checked_in":
        if not r.record.is_late and not r.extra.get("skipped"):
            return []
        m = r.record.late_minutes if r.record.is_late else \
            int((r.record.start_time - ss.slot_bounds(r.extra["skipped"][0], r.record.day)[0]).total_seconds() // 60)
        text = tr("en", "boss_late", name=t.name, m=m, label=label)
    else:
        text = tr("en", "boss_too_late", name=t.name, m=r.extra["late_min"], max=r.extra["max"], label=label)
    return [(h.telegram_id, text) for h in reminders.supervisors(db, t)]


def _fmt(lang: str, r: att.Result) -> str:
    if r.code == "checked_in":
        rec = r.record
        msg = tr(lang, "checked_in", t=f"{rec.start_time:%H:%M}", d=r.distance_m,
                 late=tr(lang, "late", m=rec.late_minutes) if rec.is_late else tr(lang, "on_time"))
        if rec.end_slot_id:
            msg += tr(lang, "double", label=rec.slots_label, end=f"{r.extra['slots'][-1].end:%H:%M}")
        if testmode.FLAG in (rec.flags or "").split(","):
            msg += "\n" + tr(lang, "test_rec")
        if r.extra.get("skipped"):
            first = r.extra["skipped"][0]
            late = int((rec.start_time - datetime.combine(rec.day, first.start)).total_seconds() // 60)
            msg += tr(lang, "skipped", late=late, first=first.label, max=r.extra["max"])
        return msg
    if r.code == "too_early":
        return tr(lang, "too_early", s=f"{r.extra['start']:%H:%M}", t=f"{r.extra['opens']:%H:%M}")
    if r.code == "too_late":
        return tr(lang, "too_late", m=r.extra["late_min"], max=r.extra["max"])
    if r.code == "checked_out":
        return tr(lang, "checked_out", m=r.record.duration_min, early=tr(lang, "early") if r.record.early_end else "")
    if r.code == "outside":
        return tr(lang, "outside", d=r.distance_m, r=r.radius_m)
    return tr(lang, r.code if r.code != "not_approved" else "not_approved")


@router.callback_query(F.data.startswith("tact:"))
async def teach_actions(c: CallbackQuery):
    ta_id = int(c.data.split(":")[1])
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        ta = db.get(TeacherAttendance, ta_id)
        if not t or not ta or ta.teacher_id != t.id:
            return await c.answer(tr("en", "sa_notyours"), show_alert=True)
        rows = [[btn(tr(t.lang, "b_do_sa"), f"sa:o:{ta_id}:0")]]
        if ta.status == "open":
            rows.append([btn(tr(t.lang, "b_do_end"), f"end:{ta_id}")])
        rows.append([btn(tr(t.lang, "b_classes"), "today"), btn(tr(t.lang, "b_close"), "x")])
        label = rec_label(db, ta)
        await safe_edit(c.message, tr(t.lang, "teach_actions", label=label), ikb(rows))
    await c.answer()


# ------------------------------------------------------------------ student attendance
@router.message(F.text.in_(all_langs("b_sa")))
async def sa_menu(m: Message):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if not t:
            return
        recs = db.scalars(select(TeacherAttendance).where(TeacherAttendance.teacher_id == t.id,
                                                          TeacherAttendance.day == ss.now_local().date())
                          .order_by(TeacherAttendance.start_time)).all()
        if not recs:
            return await m.answer(tr(t.lang, "sa_need_start"))
        rows = [[btn(rec_label(db, r),
                     f"sa:o:{r.id}:0")] for r in recs]
        rows.append([btn(tr(t.lang, "b_close"), "x")])
        await m.answer(tr(t.lang, "sa_pick"), reply_markup=ikb(rows))


def sa_view(db, t: Teacher, ta: TeacherAttendance, page: int):
    lang = t.lang
    marks = sa.open_marks(db, ta, t.teacher_code)
    names = {s.id: s for s in db.scalars(select(Student).where(Student.class_id == ta.class_id))}
    if not marks:
        return tr(lang, "sa_none"), ikb([[btn(tr(lang, "b_close"), "x")]])
    pages = max((len(marks) - 1) // PAGE + 1, 1)
    page = max(0, min(page, pages - 1))
    s = sa.summary(db, ta.id)
    cls, slot, sub = db.get(ClassGroup, ta.class_id), db.get(SessionSlot, ta.slot_id), db.get(Subject, ta.subject_id)
    text = tr(lang, "sa_head", cls=cls.name, label=rec_label(db, ta), p=s["present"], a=s["absent"],
              l=s["late"], m=s["permission"], n=s["total"])
    if sa.is_locked(db, ta):
        text += "\n" + tr(lang, "sa_locked")
    rows = []
    for mk in marks[page * PAGE:(page + 1) * PAGE]:
        st = names[mk.student_id]
        rows.append([btn(f"{sa.EMOJI[mk.status]}{sa.SELF if mk.method == 'self' else ''} {st.name}", f"sa:t:{ta.id}:{st.id}:{page}")])
    nav = []
    if page > 0:
        nav.append(btn("◀", f"sa:o:{ta.id}:{page - 1}"))
    nav.append(btn(f"{page + 1}/{pages}", "noop"))
    if page < pages - 1:
        nav.append(btn("▶", f"sa:o:{ta.id}:{page + 1}"))
    rows.append(nav)
    rows.append([btn(tr(lang, "b_allp"), f"sa:a:{ta.id}:{page}"), btn(tr(lang, "b_submit"), f"sa:s:{ta.id}")])
    rows.append([btn(tr(lang, "b_close"), "x")])
    return text, ikb(rows)


def survey_view(db, t: Teacher, ta: TeacherAttendance):
    lang = t.lang
    sv = db.scalar(select(SessionSurvey).where(SessionSurvey.ta_id == ta.id))
    chosen_ = set((sv.issues if sv else "").split(","))
    s = sa.summary(db, ta.id)
    rows = []
    for i in sa.ISSUES:
        rows.append([btn(("☑ " if i in chosen_ else "☐ ") + tr(lang, f"i_{i}"), f"sa:i:{ta.id}:{i}")])
    rows.append([btn(tr(lang, "b_done"), f"sa:d:{ta.id}")])
    return tr(lang, "survey", p=s["present"], a=s["absent"], l=s["late"], m=s["permission"]), ikb(rows)


@router.callback_query(F.data.startswith("sa:"))
async def sa_cb(c: CallbackQuery):
    p = c.data.split(":")
    act, ta_id = p[1], int(p[2])
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        ta = db.get(TeacherAttendance, ta_id)
        if not t or t.status != "approved" or not ta or ta.teacher_id != t.id:
            return await c.answer(tr(t.lang if t else "en", "sa_notyours"), show_alert=True)
        lang = t.lang
        try:
            if act == "o":
                text, kb = sa_view(db, t, ta, int(p[3]))
            elif act == "t":
                sa.cycle_status(db, t, ta_id, int(p[3]))
                text, kb = sa_view(db, t, ta, int(p[4]))
            elif act == "a":
                sa.mark_all(db, t, ta_id, "present")
                text, kb = sa_view(db, t, ta, int(p[3]))
            elif act == "s":
                sa.submit(db, t, ta_id)
                text, kb = survey_view(db, t, ta)
            elif act == "i":
                sv = db.scalar(select(SessionSurvey).where(SessionSurvey.ta_id == ta_id)) or sa.submit(db, t, ta_id)
                cur = [x for x in (sv.issues or "").split(",") if x]
                issue = p[3]
                if issue == "none":
                    cur = ["none"] if "none" not in cur else []
                else:
                    cur = [x for x in cur if x != "none"]
                    cur = cur + [issue] if issue not in cur else [x for x in cur if x != issue]
                sa.submit(db, t, ta_id, issues=cur)
                text, kb = survey_view(db, t, ta)
            elif act == "d":
                s = sa.summary(db, ta_id)
                text, kb = tr(lang, "saved") + f"  ✅ {s['present']}  ❌ {s['absent']}  🕒 {s['late']}  📝 {s['permission']}", None
            else:
                return await c.answer()
        except sa.AttendanceError as e:
            return await c.answer(tr(lang, "sa_locked" if str(e) == "locked" else "sa_notyours"), show_alert=True)
        await safe_edit(c.message, text, kb)
    await c.answer()


# ------------------------------------------------------------------ leave
def _lv_rows(lang, items):
    return [[btn(tr(lang, f"lv_{k}"), f"lv:k:{k}")] for k in leave.KINDS] + items


@router.message(F.text.in_(all_langs("b_leave")))
async def leave_menu(m: Message):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if not t:
            return
        lang = t.lang
        mine = db.scalars(select(LeaveRequest).where(LeaveRequest.teacher_id == t.id).order_by(LeaveRequest.id.desc()).limit(5)).all()
        icons = {"pending": "⏳", "approved": "✅", "rejected": "❌", "cancelled": "🚫"}
        lines = [f"{icons[r.status]} {r.date_from:%d %b}→{r.date_to:%d %b} {r.kind}" for r in mine]
        text = tr(lang, "lv_kind") + ("\n\n" + tr(lang, "lv_list") + "\n" + "\n".join(lines) if lines else "")
        extra = [[btn(tr(lang, "b_lv_cancel", i=r.id), f"lv:c:{r.id}")] for r in mine if r.status == "pending"]
        await m.answer(text, reply_markup=ikb(_lv_rows(lang, extra + [[btn(tr(lang, "b_close"), "x")]])))


@router.callback_query(F.data.startswith("lv:"))
async def leave_cb(c: CallbackQuery, state: FSMContext):
    p = c.data.split(":")
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        if not t or t.status != "approved":
            return await c.answer()
        lang = t.lang
        if p[1] == "k":  # kind chosen -> date
            today = ss.now_local().date()
            rows = [[btn(f"{(today + timedelta(days=i)):%a %d %b}", f"lv:d:{p[2]}:{i}")] for i in range(7)]
            rows.append([btn(tr(lang, "b_close"), "x")])
            await safe_edit(c.message, tr(lang, "lv_date"), ikb(rows))
        elif p[1] == "d":  # date chosen -> days
            rows = [[btn(str(n), f"lv:n:{p[2]}:{p[3]}:{n}") for n in (1, 2, 3, 5, 7)], [btn(tr(lang, "b_close"), "x")]]
            await safe_edit(c.message, tr(lang, "lv_days"), ikb(rows))
        elif p[1] == "n":  # days chosen -> reason
            await state.set_state(LeaveS.reason)
            await state.update_data(kind=p[2], off=int(p[3]), days=int(p[4]))
            await safe_edit(c.message, tr(lang, "lv_reason"), ikb([[btn(tr(lang, "b_skip"), "lv:r"), btn(tr(lang, "b_close"), "x")]]))
        elif p[1] == "r":  # skip reason
            data = await state.get_data()
            await state.clear()
            await _create_leave(c.message, db, t, data, None)
        elif p[1] == "c":
            lr = db.get(LeaveRequest, int(p[2]))
            if lr and lr.teacher_id == t.id:
                leave.cancel(db, lr)
            await safe_edit(c.message, tr(lang, "cancelled"))
    await c.answer()


@router.message(LeaveS.reason, F.text)
async def leave_reason(m: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    with SessionLocal() as db:
        t = get_teacher(db, m.from_user.id)
        await _create_leave(m, db, t, data, m.text[:500])


async def _create_leave(msg: Message, db, t: Teacher, data: dict, reason):
    lang = t.lang
    start = ss.now_local().date() + timedelta(days=data["off"])
    try:
        lr = leave.create(db, t, data["kind"], start, data["days"], reason)
    except ValueError:
        return await msg.answer(tr(lang, "lv_overlap"), reply_markup=menu_kb(lang))
    await msg.answer(tr(lang, "lv_sent", a=f"{lr.date_from:%d %b}", b=f"{lr.date_to:%d %b}"), reply_markup=menu_kb(lang))
    rules = cfgs.get_rules(db)
    if rules.notify_head:
        bot = msg.bot
        for h in db.scalars(select(Teacher).where(Teacher.telegram_id.is_not(None), Teacher.id != t.id,
                                                  Teacher.role.in_(["head", "admin", "superadmin"]))):
            if h.role == "head" and h.faculty_id != t.faculty_id:
                continue
            try:
                await bot.send_message(h.telegram_id, tr(h.lang, "lv_new_head", name=t.name, kind=lr.kind, a=f"{lr.date_from:%d %b}",
                                                          b=f"{lr.date_to:%d %b}", r=reason or "-"),
                                       reply_markup=ikb([[btn("✅", f"lva:{lr.id}:1"), btn("❌", f"lva:{lr.id}:0")]]))
            except (TelegramForbiddenError, TelegramBadRequest):
                pass


@router.callback_query(F.data.startswith("lva:"))
async def leave_decide(c: CallbackQuery):
    _, lid, ok = c.data.split(":")
    with SessionLocal() as db:
        h = get_teacher(db, c.from_user.id)
        lr = db.get(LeaveRequest, int(lid))
        t = db.get(Teacher, lr.teacher_id) if lr else None
        if not h or not lr or not (is_admin(h) or (h.role == "head" and h.faculty_id == t.faculty_id)):
            return await c.answer(tr("en", "not_admin"), show_alert=True)
        try:
            leave.decide(db, lr, ok == "1", f"bot:{h.teacher_code}")
        except ValueError:
            return await c.answer("Already decided", show_alert=True)
        await safe_edit(c.message, f"{'✅' if ok == '1' else '❌'} {t.name} {lr.date_from:%d %b}→{lr.date_to:%d %b}")
        if t.telegram_id:
            st = {"approved": "✅", "rejected": "❌"}[lr.status]
            try:
                await c.bot.send_message(t.telegram_id, tr(t.lang, "lv_decided", a=f"{lr.date_from:%d %b}", b=f"{lr.date_to:%d %b}", s=st, c=""))
            except (TelegramForbiddenError, TelegramBadRequest):
                pass
    await c.answer()


# ------------------------------------------------------------------ today / history
@router.message(F.text.in_(all_langs("b_today")))
async def my_today(m: Message):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if not t:
            return
        recs = db.scalars(select(TeacherAttendance).where(
            TeacherAttendance.teacher_id == t.id, TeacherAttendance.day == ss.now_local().date())).all()
        if not recs:
            return await m.answer(tr(t.lang, "today_none"))
        lines = []
        for r in recs:
            end = f"{r.end_time:%H:%M}" if r.end_time else "…"
            lines.append(f"{r.slots_label}: {r.start_time:%H:%M}→{end} {'⚠️ ' if r.is_late else '🟢 '}[{r.status}]")
        await m.answer("\n".join(lines))


@router.message(F.text.in_(all_langs("b_history")))
async def my_history(m: Message):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if not t:
            return
        recs = db.scalars(select(TeacherAttendance).where(TeacherAttendance.teacher_id == t.id)
                          .order_by(TeacherAttendance.id.desc()).limit(15)).all()
        await m.answer(tr(t.lang, "history") + "\n" + "\n".join(
            f"{r.day} {r.start_time:%H:%M} {r.duration_min or '-'}min [{r.status}]" for r in recs) if recs else tr(t.lang, "today_none"))


# ------------------------------------------------------------------ my schedule / my profile
@router.message(F.text.in_(all_langs("b_schedule")))
async def my_schedule(m: Message):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if not t:
            return
        text = sv.week_text(db, sv.teacher_week(db, t.id), t.lang, f"{t.name} · {t.faculty.name_en}", ss.now_local().date(),
                            t.faculty_id, show_teacher=False)
        edit = teacher_edit.buttons(db, t)[1:]
    await m.answer(text, parse_mode="HTML", reply_markup=ikb(edit) if edit else None)


def _teacher_profile(t: Teacher) -> str:
    import html
    e = lambda v: html.escape(str(v)) if v else "—"
    return tr(t.lang, "prof_t", name=e(t.name + (f" · {t.name_km}" if t.name_km else "")), code=e(t.teacher_code), fac=e(t.faculty.name_en), role=e(t.role),
              phone=e(t.phone), email=e(t.email), pos=e(t.position), deg=e(t.degree), spec=e(t.specialty))


@router.message(F.text.in_(all_langs("b_profile")))
async def my_profile(m: Message):
    from aiogram.types import FSInputFile
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if not t:
            return
        text, lang, f = _teacher_profile(t), t.lang, profiles.photo_file(t.photo)
        no = teacher_self.why_not(db, t)
        if no:
            text += "\n\n" + tr(lang, no)
        rows = teacher_edit.buttons(db, t) + ([] if no else [[btn(tr(lang, "b_photo"), "prof:photo")]])
    kb = ikb(rows + [[btn(tr(lang, "b_close"), "x")]])
    if f:
        await m.answer_photo(FSInputFile(f), caption=text, parse_mode="HTML", reply_markup=kb)
    else:
        await m.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data == "prof:photo")
async def prof_photo_ask(c: CallbackQuery, state: FSMContext):
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        lang, no = t.lang if t else "km", teacher_self.why_not(db, t)
    if no:
        return await c.answer(tr(lang, no), show_alert=True)
    if t:
        await state.set_state(ProfS.photo)
        await c.message.answer(tr(lang, "ask_photo"))
    await c.answer()


async def download_photo(m: Message) -> bytes | None:
    """Largest size of a Telegram photo, as bytes (None if too big or not a photo)."""
    if not m.photo:
        return None
    ph = m.photo[-1]
    if ph.file_size and ph.file_size > profiles.MAX_PHOTO:
        return None
    buf = await m.bot.download(ph.file_id)
    return buf.read() if buf else None


@router.message(ProfS.photo)
async def prof_photo_save(m: Message, state: FSMContext):
    data = await download_photo(m)
    with SessionLocal() as db:
        t = get_teacher(db, m.from_user.id)
        if not t:
            return await state.clear()
        lang, no = t.lang, teacher_self.why_not(db, t)
        if no:  # closed or verified in the meantime
            await state.clear()
            return await m.answer(tr(lang, no), reply_markup=menu_kb(lang))
        if not data:
            return await m.answer(tr(lang, "photo_bad"))
        try:
            teacher_self.set_field(db, t, "photo", profiles.save_photo("teacher", t.id, data, t.photo))
        except ValueError:
            return await m.answer(tr(lang, "photo_bad"))
    await state.clear()
    await m.answer(tr(lang, "photo_ok"), reply_markup=menu_kb(lang))


# ------------------------------------------------------------------ settings (teacher + admin editing from Telegram)
def settings_view(t: Teacher):
    lang = t.lang
    rows = [[btn(tr(lang, "b_lang", x="ខ្មែរ" if lang == "km" else "English"), "set:lang")],
            [btn(tr(lang, "b_notify", x=tr(lang, "on" if t.notify else "off")), "set:notify")]]
    if is_admin(t):
        rows += [[btn(tr(lang, "b_admin"), "adm")], [btn(tr(lang, "b_pending"), "pend")]]
    rows.append([btn(tr(lang, "b_close"), "x")])
    return tr(lang, "set_title"), ikb(rows)


@router.message(F.text.in_(all_langs("b_settings")))
async def settings_btn(m: Message):
    with SessionLocal() as db:
        t = await need_ok(m, db)
        if t:
            text, kb = settings_view(t)
            await m.answer(text, reply_markup=kb)


@router.callback_query(F.data.in_({"set:lang", "set:notify"}))
async def settings_toggle(c: CallbackQuery):
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        if not t:
            return await c.answer()
        if c.data == "set:lang":
            t.lang = "en" if t.lang == "km" else "km"
        else:
            t.notify = not t.notify
        db.commit()
        text, kb = settings_view(t)
        await safe_edit(c.message, text, kb)
        if c.data == "set:lang":
            await c.message.answer(tr(t.lang, "menu"), reply_markup=menu_kb(t.lang))
    await c.answer()


ADM_KEYS = {"late_after_min": (5, 0, 120), "early_end_min": (5, 0, 120), "remind_before_min": (5, 0, 120),
            "attendance_lock_hours": (6, 1, 720)}


def adm_view(db, t: Teacher):
    v = cfgs.get_all(db)
    camp = db.scalar(select(Campus).where(Campus.active == True).order_by(Campus.id))  # noqa: E712
    rows = []
    for k, (step, _, _) in ADM_KEYS.items():
        rows.append([btn("−", f"cfg:{k}:-{step}"), btn(f"{cfgs.LABELS[k][0]}: {v[k]}", "noop"), btn("+", f"cfg:{k}:{step}")])
    if camp:
        rows.append([btn("−", "camp:-10"), btn(f"Radius: {camp.radius_m:.0f} m", "noop"), btn("+", "camp:10")])
    for k in ("auto_approve_invited", "notify_head", "reminders_enabled", "teacher_edit"):
        rows.append([btn(f"{'✅' if v[k] else '⬜'} {cfgs.LABELS[k][0]}", f"cfgt:{k}")])
    ti = testmode.info(db)
    rows.append([btn(f"🧪 Test mode: ON until {ti['until']:%H:%M} - turn off" if ti["on"] else "🧪 Test mode: OFF - turn on for 2 h",
                     "tmode")])
    rows.append([btn("⬅", "set:back"), btn(tr(t.lang, "b_close"), "x")])
    return tr(t.lang, "adm_title"), ikb(rows)


@router.callback_query(F.data.startswith(("adm", "cfg:", "cfgt:", "camp:", "set:back", "tmode")))
async def admin_cb(c: CallbackQuery):
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        if not t or not is_admin(t):
            return await c.answer(tr("en", "not_admin"), show_alert=True)
        d = c.data
        if d == "set:back":
            text, kb = settings_view(t)
            await safe_edit(c.message, text, kb)
            return await c.answer()
        if d.startswith("cfg:"):
            _, k, delta = d.split(":")
            step, lo, hi = ADM_KEYS[k]
            cfgs.set_value(db, k, max(lo, min(hi, cfgs.get_all(db)[k] + int(delta))))
        elif d.startswith("cfgt:"):
            k = d.split(":")[1]
            cfgs.set_value(db, k, 0 if cfgs.get_all(db)[k] else 1)
        elif d == "tmode":
            if testmode.active(db):
                testmode.disable(db)
            else:
                testmode.enable(db, 2, False)
        elif d.startswith("camp:"):
            camp = db.scalar(select(Campus).where(Campus.active == True).order_by(Campus.id))  # noqa: E712
            if camp:
                camp.radius_m = max(20, min(2000, camp.radius_m + int(d.split(":")[1])))
                db.commit()
        text, kb = adm_view(db, t)
        await safe_edit(c.message, text, kb)
    await c.answer()


@router.callback_query(F.data.startswith(("pend", "ap:")))
async def pending_cb(c: CallbackQuery):
    with SessionLocal() as db:
        t = get_teacher(db, c.from_user.id)
        if not t or not is_admin(t):
            return await c.answer(tr("en", "not_admin"), show_alert=True)
        if c.data.startswith("ap:"):
            x = db.get(Teacher, int(c.data.split(":")[1]))
            if x and x.status == "pending":
                x.status = "approved"
                db.commit()
                try:
                    await c.bot.send_message(x.telegram_id, tr(x.lang, "approved_tg"))
                except (TelegramForbiddenError, TelegramBadRequest):
                    pass
        pend = db.scalars(select(Teacher).where(Teacher.status == "pending")).all()
        rows = [[btn(f"✅ {p.teacher_code} {p.name}", f"ap:{p.id}")] for p in pend[:20]]
        rows.append([btn("⬅", "set:back"), btn(tr(t.lang, "b_close"), "x")])
        await safe_edit(c.message, tr(t.lang, "b_pending") + (f" ({len(pend)})" if pend else "\n" + tr(t.lang, "no_pending")), ikb(rows))
    await c.answer()


# ------------------------------------------------------------------ errors (never crash, always log)
async def on_error(event: ErrorEvent):
    log.exception("handler error: %s", event.exception)
    try:
        upd = event.update
        if upd.callback_query:
            await upd.callback_query.answer(tr("en", "error"), show_alert=True)
        elif upd.message:
            await upd.message.answer(tr("en", "error"))
    except Exception:
        pass
    return True


# ------------------------------------------------------------------ background jobs
async def tick(bot: Bot):
    """Every minute: close forgotten sessions, send due reminders."""
    def work():
        with SessionLocal() as db:
            att.auto_close_open(db)
            return reminders.due_messages(db)
    try:
        msgs = await asyncio.to_thread(work)
    except Exception:
        log.exception("tick failed")
        return
    try:
        def auto():
            with SessionLocal() as db:
                return report_auto.run(db, datetime.now(config.tz).replace(tzinfo=None))
        r = await asyncio.to_thread(auto)
        if r:
            log.info("automatic report: %s", r)

        def daily():
            with SessionLocal() as db:
                return report_daily.run(db, datetime.now(config.tz).replace(tzinfo=None))
        r = await asyncio.to_thread(daily)
        if r:
            log.info("daily report: %s", r)
    except Exception:
        log.exception("automatic report failed")
    for m in msgs:
        kb = None
        if m["kind"] in ("before", "missing", "missed"):
            kb = ikb([[btn(tr("en", "reminder_open"), "today")]])
        elif m["kind"] == "end":
            kb = ikb([[btn(tr("en", "b_do_sa"), f"sa:o:{m['ta_id']}:0"), btn(tr("en", "b_do_end"), f"end:{m['ta_id']}")]])
        try:
            await bot.send_message(m["tg_id"], m["text"], reply_markup=kb)
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            log.info("reminder not delivered to %s: %s", m["tg_id"], e)
        except Exception:
            log.exception("reminder failed")


async def heartbeat():
    """Tells the dashboard that the bot process is alive (shown as 'Bot online' on every page)."""
    try:
        def w():
            with SessionLocal() as db:
                cfgs.set_text(db, "bot_heartbeat", datetime.now(timezone.utc).isoformat())
        await asyncio.to_thread(w)
    except Exception:
        log.exception("heartbeat failed")


async def nightly_backup():
    try:
        def w():
            with SessionLocal() as db:
                return backup.backup_and_push(db)
        out, pushed = await asyncio.to_thread(w)
        log.info("backup done: %s; extra destinations: %s", out, pushed)
    except Exception:
        log.exception("backup failed")


class NoToken(Exception):
    pass


async def run(handle_signals: bool = True):
    setup_logging("bot")
    if not config.bot_token or "REPLACE_ME" in config.bot_token:
        raise NoToken("Set BOT_TOKEN in .env or Settings -> About & Updates (create a bot with @BotFather).")
    init_db()
    seed()
    bot = Bot(config.bot_token)
    me = await bot.get_me()
    with SessionLocal() as db:
        cfgs.set_text(db, "bot_username", me.username or "")
    dp = Dispatcher()
    from .outreach_bot import orouter, flush_outbox
    dp.include_router(orouter)  # verify buttons + correction text first (works for teachers and students)
    dp.include_router(srouter)  # students first (their /start + location handlers must win)
    dp.include_router(teacher_edit.trouter)
    dp.include_router(router)
    dp.errors.register(on_error)
    await heartbeat()
    sched = AsyncIOScheduler(timezone=config.tz)
    sched.add_job(heartbeat, "interval", seconds=20, max_instances=1, coalesce=True)
    sched.add_job(tick, "interval", seconds=60, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(nightly_backup, "cron", hour=2, minute=0)
    sched.add_job(flush_outbox, "interval", seconds=5, args=[bot], max_instances=1, coalesce=True)
    sched.start()
    log.info("Bot @%s started", me.username)
    await dp.start_polling(bot, handle_signals=handle_signals)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except NoToken as e:
        raise SystemExit(str(e))
