"""Student side of the bot: link by scanning the QR card, my attendance, location check-in."""
import logging
from datetime import datetime
from aiogram import F, Router
from aiogram.filters import CommandStart, CommandObject, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from sqlalchemy import select
from ..config import config
from ..db import SessionLocal
from ..models import Student, ClassGroup, SessionSlot, Subject
from ..services import student_self as ssf, sessions as ss
from .i18n import tr, all_langs

srouter = Router()
log = logging.getLogger("ppi.bot.student")


class SFlow(StatesGroup):
    wait_loc = State()


def get_student(db, tg_id: int) -> Student | None:
    return db.scalar(select(Student).where(Student.telegram_id == tg_id))


class IsStudent(Filter):
    async def __call__(self, m: Message) -> bool:
        with SessionLocal() as db:
            return get_student(db, m.from_user.id) is not None


def smenu(lang: str) -> ReplyKeyboardMarkup:
    b = lambda k: KeyboardButton(text=tr(lang, k))
    return ReplyKeyboardMarkup(keyboard=[[b("sb_checkin")], [b("sb_att"), b("sb_lang")]], resize_keyboard=True)


def sloc(lang: str) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=tr(lang, "send_loc"), request_location=True)],
                                         [KeyboardButton(text=tr(lang, "b_cancel"))]], resize_keyboard=True)


@srouter.message(CommandStart(deep_link=True, magic=F.args.startswith(ssf.PREFIX)))
async def link_by_qr(m: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    token = (command.args or "")[len(ssf.PREFIX):].strip()
    with SessionLocal() as db:
        existing = get_student(db, m.from_user.id)
        if existing:  # already linked: just show the menu
            return await m.answer(tr(existing.lang, "stu_menu"), reply_markup=smenu(existing.lang))
        code, st = ssf.link(db, token, m.from_user.id)
        if not st:
            return await m.answer(tr("km", code) + "\n" + tr("en", code))
        cls = db.get(ClassGroup, st.class_id)
        await m.answer(tr(st.lang, "stu_ok", name=st.name, cls=f"{cls.faculty.name_en} · Y{cls.year} · {cls.name}"),
                       reply_markup=smenu(st.lang))


@srouter.message(CommandStart(), IsStudent())
async def student_start(m: Message, state: FSMContext):
    await state.clear()
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        await m.answer(tr(st.lang, "stu_menu"), reply_markup=smenu(st.lang))


@srouter.message(F.text.in_(all_langs("sb_checkin")), IsStudent())
async def ask_checkin(m: Message, state: FSMContext):
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        ta = ssf.open_session_for(db, st)
        if not ta:
            return await m.answer(tr(st.lang, "no_session"))
        slot, sub = db.get(SessionSlot, ta.slot_id), db.get(Subject, ta.subject_id)
        label = f"{slot.label} · {sub.name if sub else ''}"
        lang = st.lang
    await state.set_state(SFlow.wait_loc)
    await m.answer(tr(lang, "sc_ask", label=label), reply_markup=sloc(lang))


@srouter.message(SFlow.wait_loc, F.location)
async def got_location(m: Message, state: FSMContext):
    sent = datetime.fromtimestamp(m.date.timestamp(), config.tz).replace(tzinfo=None)
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        r = ssf.check_in(db, st, lat=m.location.latitude, lng=m.location.longitude,
                         accuracy=m.location.horizontal_accuracy, sent_at=sent, forwarded=bool(m.forward_origin))
        lang = st.lang
        if r.ok:
            text = tr(lang, "sc_ok", status=tr(lang, f"st_{r.extra['status']}"), t=f"{ss.now_local():%H:%M}", d=r.distance_m)
        elif r.code == "outside":
            text = tr(lang, "outside", d=r.distance_m, r=r.radius_m)
        else:
            text = tr(lang, {"already": "sc_already", "permission": "sc_perm"}.get(r.code, r.code))
    await state.clear()
    await m.answer(text, reply_markup=smenu(lang))


@srouter.message(F.text.in_(all_langs("sb_att")), IsStudent())
async def my_att(m: Message):
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        d, lang = ssf.my_attendance(db, st), st.lang
        if not d["total"]:
            return await m.answer(tr(lang, "sa_my_none"))
        icon = {"present": "✅", "absent": "❌", "late": "🕒", "permission": "📝"}
        lines = "\n".join(f"{icon[x['status']]} {x['day']:%d %b} {x['slot']}{' 📍' if x['self'] else ''}" for x in d["recent"])
        c = d["counts"]
        await m.answer(tr(lang, "sa_my", p=c["present"], a=c["absent"], l=c["late"], m=c["permission"],
                          r=f"{d['rate']}%" if d["rate"] is not None else "-", lines=lines))


@srouter.message(F.text.in_(all_langs("sb_lang")), IsStudent())
async def toggle_lang(m: Message):
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        st.lang = "en" if st.lang == "km" else "km"
        db.commit()
        await m.answer(tr(st.lang, "stu_menu"), reply_markup=smenu(st.lang))


@srouter.message(F.text.in_(all_langs("b_cancel")), IsStudent())
async def student_cancel(m: Message, state: FSMContext):
    await state.clear()
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        await m.answer(tr(st.lang, "cancelled"), reply_markup=smenu(st.lang))
