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
from ..services import student_self as ssf, sessions as ss, profiles, schedule_view as sv
from .i18n import tr, all_langs

srouter = Router()
log = logging.getLogger("ppi.bot.student")


class SFlow(StatesGroup):
    wait_loc = State()


class SReg(StatesGroup):
    gender = State()
    dob = State()
    phone = State()
    parent = State()
    pphone = State()
    address = State()
    photo = State()


def get_student(db, tg_id: int) -> Student | None:
    return db.scalar(select(Student).where(Student.telegram_id == tg_id))


class IsStudent(Filter):
    async def __call__(self, m: Message) -> bool:
        with SessionLocal() as db:
            return get_student(db, m.from_user.id) is not None


def smenu(lang: str, st: Student | None = None) -> ReplyKeyboardMarkup:
    b = lambda k: KeyboardButton(text=tr(lang, k))
    rows = [[b("sb_checkin")], [b("sb_att"), b("sb_schedule")], [b("sb_profile"), b("sb_lang")], [b("b_events")]]
    if st is not None and profiles.student_missing(st):
        rows.insert(1, [b("sb_register")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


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
            return await m.answer(tr(existing.lang, "stu_menu"), reply_markup=smenu(existing.lang, existing))
        code, st = ssf.link(db, token, m.from_user.id)
        if not st:
            return await m.answer(tr("km", code) + "\n" + tr("en", code))
        cls = db.get(ClassGroup, st.class_id)
        await m.answer(tr(st.lang, "stu_ok", name=st.name, cls=f"{cls.faculty.name_en} · Y{cls.year} · {cls.name}"),
                       reply_markup=smenu(st.lang, st))
        lang, need = st.lang, bool(profiles.student_missing(st))
    if need:  # straight into registration after the first scan
        await reg_start(m, state, lang)


@srouter.message(CommandStart(), IsStudent())
async def student_start(m: Message, state: FSMContext):
    await state.clear()
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        await m.answer(tr(st.lang, "stu_menu"), reply_markup=smenu(st.lang, st))


@srouter.message(F.text.in_(all_langs("sb_checkin")), IsStudent())
async def ask_checkin(m: Message, state: FSMContext):
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        if st.status != "active":
            return await m.answer(tr(st.lang, "stu_left"))
        ta = ssf.open_session_for(db, st)
        if not ta:
            return await m.answer(tr(st.lang, "no_session"))
        sub = db.get(Subject, ta.subject_id)
        label = f"{ta.slots_label} · {sub.name if sub else ''}"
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
        await m.answer(tr(st.lang, "stu_menu"), reply_markup=smenu(st.lang, st))


@srouter.message(F.text.in_(all_langs("b_cancel")), IsStudent())
async def student_cancel(m: Message, state: FSMContext):
    await state.clear()
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        await m.answer(tr(st.lang, "cancelled"), reply_markup=smenu(st.lang, st))


# ------------------------------------------------------------------ schedule / profile / registration (v3.4)
@srouter.message(F.text.in_(all_langs("sb_schedule")), IsStudent())
async def my_schedule(m: Message):
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        cls = db.get(ClassGroup, st.class_id)
        text = sv.week_text(db, sv.class_week(db, st.class_id), st.lang, f"{cls.faculty.name_en} · Y{cls.year} · {cls.name}",
                            ss.now_local().date(), cls.faculty_id, show_teacher=True)
    await m.answer(text, parse_mode="HTML")


def profile_text(db, st: Student) -> str:
    import html
    e = lambda v: html.escape(str(v)) if v else "—"
    cls = db.get(ClassGroup, st.class_id)
    g = profiles.GENDERS.get(st.gender or "", ("—", "—"))[1 if st.lang == "km" else 0]
    miss = profiles.student_missing(st)
    return tr(st.lang, "sprof", name=e(st.name), code=e(st.student_code), cls=e(f"Y{cls.year} · {cls.name}"), g=g,
              dob=f"{st.dob:%d/%m/%Y}" if st.dob else "—", phone=e(st.phone), pn=e(st.parent_name), pp=e(st.parent_phone),
              addr=e(st.address), photo=tr(st.lang, "yes") if st.photo else tr(st.lang, "no"),
              todo=tr(st.lang, "sprof_todo", x=", ".join(miss)) if miss else "")


@srouter.message(F.text.in_(all_langs("sb_profile")), IsStudent())
async def my_profile(m: Message):
    from aiogram.types import FSInputFile
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        text, f = profile_text(db, st), profiles.photo_file(st.photo)
        kb = smenu(st.lang, st)
    if f:
        await m.answer_photo(FSInputFile(f), caption=text, parse_mode="HTML", reply_markup=kb)
    else:
        await m.answer(text, parse_mode="HTML", reply_markup=kb)


def _step_kb(lang: str, *extra: list) -> ReplyKeyboardMarkup:
    rows = [list(r) for r in extra] + [[KeyboardButton(text=tr(lang, "b_skip_step")), KeyboardButton(text=tr(lang, "b_cancel"))]]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def _skip(m: Message) -> bool:
    return (m.text or "") in all_langs("b_skip_step")


async def reg_start(m: Message, state: FSMContext, lang: str):
    await state.set_state(SReg.gender)
    await m.answer(tr(lang, "reg_intro", n=7))
    await m.answer(tr(lang, "reg_gender"), reply_markup=_step_kb(lang, [KeyboardButton(text=tr(lang, "g_male")),
                                                                         KeyboardButton(text=tr(lang, "g_female")),
                                                                         KeyboardButton(text=tr(lang, "g_other"))]))


@srouter.message(F.text.in_(all_langs("sb_register")), IsStudent())
async def reg_begin(m: Message, state: FSMContext):
    with SessionLocal() as db:
        lang = get_student(db, m.from_user.id).lang
    await reg_start(m, state, lang)


def _save(tg_id: int, **kw) -> Student:
    with SessionLocal() as db:
        st = get_student(db, tg_id)
        for k, v in kw.items():
            setattr(st, k, v)
        if not profiles.student_missing(st) and not st.registered_at:
            st.registered_at = ss.now_local()
        db.commit()
        return st


def _lang(tg_id: int) -> str:
    with SessionLocal() as db:
        st = get_student(db, tg_id)
        return st.lang if st else "km"


@srouter.message(SReg.gender, F.text)
async def reg_gender(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        g = {tr(x, k): v for x in ("en", "km") for k, v in (("g_male", "male"), ("g_female", "female"), ("g_other", "other"))}
        _save(m.from_user.id, gender=g.get(m.text) or profiles.gender(m.text))
    await state.set_state(SReg.dob)
    await m.answer(tr(lang, "reg_dob"), reply_markup=_step_kb(lang))


@srouter.message(SReg.dob, F.text)
async def reg_dob(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        d = profiles.parse_day(m.text)
        if not d:
            return await m.answer(tr(lang, "reg_dob_bad"))
        _save(m.from_user.id, dob=d)
    await state.set_state(SReg.phone)
    await m.answer(tr(lang, "reg_phone"), reply_markup=_step_kb(lang, [KeyboardButton(text=tr(lang, "reg_share"), request_contact=True)]))


def _phone(v: str) -> str | None:
    digits = "".join(ch for ch in v if ch.isdigit() or ch == "+")
    return digits if 8 <= len(digits.lstrip("+")) <= 15 else None


@srouter.message(SReg.phone)
async def reg_phone(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if m.contact:
        if m.contact.user_id != m.from_user.id:
            return await m.answer(tr(lang, "reg_phone_bad"))
        _save(m.from_user.id, phone=m.contact.phone_number)
    elif not _skip(m):
        ph = _phone(m.text or "")
        if not ph:
            return await m.answer(tr(lang, "reg_phone_bad"))
        _save(m.from_user.id, phone=ph)
    await state.set_state(SReg.parent)
    await m.answer(tr(lang, "reg_parent"), reply_markup=_step_kb(lang))


@srouter.message(SReg.parent, F.text)
async def reg_parent(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        _save(m.from_user.id, parent_name=m.text.strip()[:120])
    await state.set_state(SReg.pphone)
    await m.answer(tr(lang, "reg_pphone"), reply_markup=_step_kb(lang))


@srouter.message(SReg.pphone, F.text)
async def reg_pphone(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        ph = _phone(m.text)
        if not ph:
            return await m.answer(tr(lang, "reg_phone_bad"))
        _save(m.from_user.id, parent_phone=ph)
    await state.set_state(SReg.address)
    await m.answer(tr(lang, "reg_address"), reply_markup=_step_kb(lang))


@srouter.message(SReg.address, F.text)
async def reg_address(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        _save(m.from_user.id, address=m.text.strip()[:250])
    await state.set_state(SReg.photo)
    await m.answer(tr(lang, "reg_photo"), reply_markup=_step_kb(lang))


@srouter.message(SReg.photo)
async def reg_photo(m: Message, state: FSMContext):
    from .main import download_photo
    lang = _lang(m.from_user.id)
    if not _skip(m):
        data = await download_photo(m)
        if not data:
            return await m.answer(tr(lang, "photo_bad"))
        with SessionLocal() as db:
            st = get_student(db, m.from_user.id)
            try:
                name = profiles.save_photo("student", st.id, data, st.photo)
            except ValueError:
                return await m.answer(tr(lang, "photo_bad"))
        _save(m.from_user.id, photo=name)
    await state.clear()
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        text, kb = profile_text(db, st), smenu(st.lang, st)
    await m.answer(tr(lang, "reg_done") + "\n\n" + text, parse_mode="HTML", reply_markup=kb)
