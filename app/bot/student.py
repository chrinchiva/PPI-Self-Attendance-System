"""Student side of the bot: link by scanning the QR card, my attendance, location check-in."""
import logging
import re
from datetime import datetime
from aiogram import F, Router
from aiogram.filters import CommandStart, CommandObject, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, ReplyKeyboardMarkup, KeyboardButton
from sqlalchemy import select
from ..config import config
from ..db import SessionLocal
from ..models import Student, ClassGroup, SessionSlot, Subject
from ..services import student_self as ssf, sessions as ss, profiles, schedule_view as sv, info_change as ic, seats
from .i18n import T, tr, all_langs

srouter = Router()
log = logging.getLogger("ppi.bot.student")


class SFlow(StatesGroup):
    wait_loc = State()


class SReg(StatesGroup):
    name = State()  # name + code: sample students only
    code = State()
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
    if st is not None and not st.admin_locked and (st.seat or profiles.student_missing(st)):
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
        await m.answer(tr(st.lang, "seat_ok" if st.seat else "stu_ok", name=st.name,
                          cls=f"{cls.faculty.name_en} · Y{cls.year} · {cls.name}"),
                       reply_markup=smenu(st.lang, st))
        lang, need = st.lang, not st.admin_locked and bool(st.seat or profiles.student_missing(st))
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
    none = tr(st.lang, "seat_none")
    return tr(st.lang, "sprof", name=none if st.seat and seats.sample_name(st) else e(st.name),
              code=none if st.seat and seats.sample_code(st) else e(st.student_code), cls=e(f"Y{cls.year} · {cls.name}"), g=g,
              dob=f"{st.dob:%d/%m/%Y}" if st.dob else "—", phone=e(st.phone), pn=e(st.parent_name), pp=e(st.parent_phone),
              addr=e(st.address), photo=tr(st.lang, "yes") if st.photo else tr(st.lang, "no"),
              todo=tr(st.lang, "adm_locked") if st.admin_locked else
              tr(st.lang, "sprof_todo", x=", ".join(miss)) if miss else "")


@srouter.message(F.text.in_(all_langs("sb_profile")), IsStudent())
async def my_profile(m: Message):
    from aiogram.types import FSInputFile
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        text, f, seat = profile_text(db, st), profiles.photo_file(st.photo), bool(st.seat)
        wait = ic.pending(db, st)
        if wait:
            text += "\n" + tr(st.lang, "ch_waiting", x=", ".join(ic.label(k, st.lang) for k in wait))
        kb = None if seat or st.admin_locked else InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=tr(st.lang, "b_change"), callback_data="ch:menu")]])
    if f:
        await m.answer_photo(FSInputFile(f), caption=text, parse_mode="HTML", reply_markup=kb)
    else:
        await m.answer(text, parse_mode="HTML", reply_markup=kb)
    if seat:
        await seat_panel(m, m.from_user.id)


# ------------------------------------------------------------------ sample student: edit freely until the admin verifies
SEAT_STEPS = [("name", SReg.name, "reg_name"), ("student_code", SReg.code, "reg_scode")]


def steps_for(st: Student) -> list:
    return (SEAT_STEPS if st.seat else []) + STEPS


def _field_label(lang: str, field: str) -> str:
    return tr(lang, {"name": "seat_name", "student_code": "seat_code"}[field]) if field in ("name", "student_code") else ic.label(field, lang)


def question(st: Student, step, numbered: bool = True) -> str:
    """Question text; the numbers follow this student's own list of steps."""
    q = re.sub(r"^\d+\)\s*", "", tr(st.lang, step[2]))
    return f"{[s[0] for s in steps_for(st)].index(step[0]) + 1}) {q}" if numbered else q


def seat_view(st: Student) -> tuple[str, InlineKeyboardMarkup]:
    miss = seats.missing(st)
    text = tr(st.lang, "seat_todo", x=", ".join(_field_label(st.lang, f) for f in miss)) if miss else \
        tr(st.lang, "seat_wait" if st.seat == "sent" else "seat_check")
    b = [InlineKeyboardButton(text=("⚠️ " if f in miss else "✏️ ") + _field_label(st.lang, f), callback_data=f"se:{f}")
         for f, _, _ in steps_for(st)]
    rows = [b[i:i + 2] for i in range(0, len(b), 2)]
    if not miss and st.seat != "sent":
        rows.insert(0, [InlineKeyboardButton(text=tr(st.lang, "b_seat_send"), callback_data="se:send")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def seat_panel(m: Message, tg_id: int):
    with SessionLocal() as db:
        st = get_student(db, tg_id)
        if st is None or not st.seat:
            return
        text, kb = seat_view(st)
    await m.answer(text, reply_markup=kb)


@srouter.callback_query(F.data.startswith("se:"))
async def seat_cb(c: CallbackQuery, state: FSMContext):
    what = c.data[3:]
    with SessionLocal() as db:
        st = get_student(db, c.from_user.id)
        if st is None:
            return await c.answer()
        if st.status != "active":
            return await c.answer(tr(st.lang, "stu_left"), show_alert=True)
        if not st.seat:  # verified in the meantime
            return await c.answer(tr(st.lang, "adm_locked"), show_alert=True)
        lang = st.lang
        if what == "send":
            await state.clear()
            text, kb = (tr(lang, "seat_sent"), smenu(lang, st)) if seats.send(db, st) else seat_view(st)
        else:
            step = next((x for x in steps_for(st) if x[0] == what), None)
            if step is None:
                return await c.answer()
            await state.set_state(step[1])
            await state.update_data(one=True)
            text, kb = question(st, step, numbered=False), ask_kb(lang, what, skip=False)
    await c.message.answer(text, reply_markup=kb)
    await c.answer()


def _step_kb(lang: str, *extra: list) -> ReplyKeyboardMarkup:
    rows = [list(r) for r in extra] + [[KeyboardButton(text=tr(lang, "b_skip_step")), KeyboardButton(text=tr(lang, "b_cancel"))]]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def _skip(m: Message) -> bool:
    return (m.text or "") in all_langs("b_skip_step")


def ask_kb(lang: str, field: str, skip: bool = True) -> ReplyKeyboardMarkup:
    """Keyboard for entering one field (registration step or change request)."""
    rows = {"gender": [[KeyboardButton(text=tr(lang, k)) for k in ("g_male", "g_female", "g_other")]],
            "phone": [[KeyboardButton(text=tr(lang, "reg_share"), request_contact=True)]]}.get(field, [])
    if skip:
        return _step_kb(lang, *rows)
    return ReplyKeyboardMarkup(keyboard=rows + [[KeyboardButton(text=tr(lang, "b_cancel"))]], resize_keyboard=True)


# registration steps in order: (student field, state, question)
STEPS = [("gender", SReg.gender, "reg_gender"), ("dob", SReg.dob, "reg_dob"), ("phone", SReg.phone, "reg_phone"),
         ("parent_name", SReg.parent, "reg_parent"), ("parent_phone", SReg.pphone, "reg_pphone"),
         ("address", SReg.address, "reg_address"), ("photo", SReg.photo, "reg_photo")]


def next_step(st: Student, after: str | None = None):
    """Next step after field `after`. Once registered / verified, filled fields are locked and skipped."""
    if st.admin_locked:
        return None
    steps = steps_for(st)
    names = [f for f, _, _ in steps]
    for step in steps[names.index(after) + 1 if after in names else 0:]:
        if not (ic.locked(st) and getattr(st, step[0])):
            return step
    return None


async def _advance(m: Message, state: FSMContext, after: str | None = None):
    one = bool((await state.get_data()).get("one"))  # only this field was asked (sample student correcting something)
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        lang, step, seat, final = st.lang, None if one else next_step(st, after), bool(st.seat), st.admin_locked
        text, kb = profile_text(db, st), smenu(st.lang, st)
        ask = question(st, step) if step else ""
    if step is None:
        await state.clear()
        if seat:
            await m.answer(text, parse_mode="HTML", reply_markup=kb)
            return await seat_panel(m, m.from_user.id)
        return await m.answer(("" if final else tr(lang, "reg_done") + "\n\n") + text, parse_mode="HTML", reply_markup=kb)
    await state.set_state(step[1])
    await m.answer(ask, reply_markup=ask_kb(lang, step[0], skip=step[0] != "name"))


async def reg_start(m: Message, state: FSMContext, lang: str):
    with SessionLocal() as db:
        n = len(steps_for(get_student(db, m.from_user.id)))
    await state.clear()
    await m.answer(tr(lang, "reg_intro", n=n))
    await _advance(m, state)


@srouter.message(F.text.in_(all_langs("sb_register")), IsStudent())
async def reg_begin(m: Message, state: FSMContext):
    with SessionLocal() as db:
        st = get_student(db, m.from_user.id)
        lang = st.lang
        if st.admin_locked:
            await state.clear()
            return await m.answer(tr(lang, "adm_locked"), reply_markup=smenu(lang, st))
        if ic.locked(st) and not profiles.student_missing(st):  # an old keyboard may still show the button
            await state.clear()
            return await m.answer(tr(lang, "reg_locked"), reply_markup=smenu(lang, st))
        if st.seat and not seats.missing(st):  # everything is there: check, correct or send
            await state.clear()
            return await seat_panel(m, m.from_user.id)
    await reg_start(m, state, lang)


def _save(tg_id: int, **kw) -> Student:
    with SessionLocal() as db:
        st = get_student(db, tg_id)
        if st.admin_locked:  # verified while they were typing
            return st
        lock = ic.locked(st)
        for k, v in kw.items():
            if not (lock and getattr(st, k)):  # locked: only empty fields may be filled in directly
                setattr(st, k, v)
        if not st.seat and not profiles.student_missing(st) and not st.registered_at:
            st.registered_at = ss.now_local()
        db.commit()
        return st


def _lang(tg_id: int) -> str:
    with SessionLocal() as db:
        st = get_student(db, tg_id)
        return st.lang if st else "km"


def _menu_text(v: str) -> bool:
    return any(v == x for lang in T.values() for x in lang.values())


@srouter.message(SReg.name, F.text)
async def reg_name(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    name = None if _menu_text(m.text) else seats.clean_name(m.text)
    if not name:
        return await m.answer(tr(lang, "name_bad"))
    _save(m.from_user.id, name=name)  # ignored when an admin verified in the meantime
    await _advance(m, state, "name")


@srouter.message(SReg.code, F.text)
async def reg_code(m: Message, state: FSMContext):
    if not _skip(m):
        with SessionLocal() as db:
            st = get_student(db, m.from_user.id)
            lang, r = st.lang, "ok" if not st.seat else seats.set_code(db, st, m.text)
        if r != "ok":
            return await m.answer(tr(lang, r))
    await _advance(m, state, "student_code")


@srouter.message(SReg.gender, F.text)
async def reg_gender(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        g = {tr(x, k): v for x in ("en", "km") for k, v in (("g_male", "male"), ("g_female", "female"), ("g_other", "other"))}
        _save(m.from_user.id, gender=g.get(m.text) or profiles.gender(m.text))
    await _advance(m, state, "gender")


@srouter.message(SReg.dob, F.text)
async def reg_dob(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        d = profiles.parse_day(m.text)
        if not d:
            return await m.answer(tr(lang, "reg_dob_bad"))
        _save(m.from_user.id, dob=d)
    await _advance(m, state, "dob")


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
    await _advance(m, state, "phone")


@srouter.message(SReg.parent, F.text)
async def reg_parent(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        _save(m.from_user.id, parent_name=m.text.strip()[:120])
    await _advance(m, state, "parent_name")


@srouter.message(SReg.pphone, F.text)
async def reg_pphone(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        ph = _phone(m.text)
        if not ph:
            return await m.answer(tr(lang, "reg_phone_bad"))
        _save(m.from_user.id, parent_phone=ph)
    await _advance(m, state, "parent_phone")


@srouter.message(SReg.address, F.text)
async def reg_address(m: Message, state: FSMContext):
    lang = _lang(m.from_user.id)
    if not _skip(m):
        _save(m.from_user.id, address=m.text.strip()[:250])
    await _advance(m, state, "address")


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
            if st.admin_locked or (ic.locked(st) and st.photo):
                return await _advance(m, state, "photo")
            try:
                name = profiles.save_photo("student", st.id, data, st.photo)
            except ValueError:
                return await m.answer(tr(lang, "photo_bad"))
        _save(m.from_user.id, photo=name)
    await _advance(m, state, "photo")
