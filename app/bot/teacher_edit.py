"""Bot: a teacher edits their own information and weekly classes (rules in services/teacher_self.py).

Callback data:  te:i            information menu        te:f:<field>   ask one field
                te:l            my classes              te:e:<id>      one lesson          te:r:<id> / te:R:<id>  remove / confirm
                te:w:<id>:<weekday>:<slot>:<class>:<subject>   choose step by step; "-" = not chosen yet, id 0 = new lesson,
                                class "f" = choose department, "f3" = classes of department 3, subject "a" = subjects of all years
"""
import html

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from ..db import SessionLocal
from ..models import ClassGroup, Faculty, SessionSlot, Subject, Teacher
from ..services import outreach as orc, profiles, teacher_self as ts
from ..services.schedule_view import DAYS_EN, DAYS_KM
from .i18n import T, tr

trouter = Router()


class TeachS(StatesGroup):
    value = State()


def _b(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text[:60], callback_data=data)


def _teacher(db, tg_id: int) -> Teacher | None:
    return db.scalar(select(Teacher).where(Teacher.telegram_id == tg_id))


def label(field: str, lang: str) -> str:
    return ("Photo", "រូបថត")[lang == "km"] if field == "photo" else orc.L[field][lang == "km"]


def buttons(db, t: Teacher) -> list[list[InlineKeyboardButton]]:
    """Rows for My profile / My schedule; empty when the teacher may not edit."""
    return [] if ts.why_not(db, t) else [[_b(tr(t.lang, "te_info"), "te:i")], [_b(tr(t.lang, "te_classes"), "te:l")]]


def _days(lang: str) -> list[str]:
    return DAYS_KM if lang == "km" else DAYS_EN


# ------------------------------------------------------------------ screens (pure: text, keyboard)
def info_view(t: Teacher):
    b = [_b(("✏️ " if getattr(t, f) else "⚠️ ") + label(f, t.lang), f"te:f:{f}") for f in ts.FIELDS]
    return tr(t.lang, "te_pick"), InlineKeyboardMarkup(inline_keyboard=[b[i:i + 2] for i in range(0, len(b), 2)]
                                                       + [[_b(tr(t.lang, "te_classes"), "te:l")], [_b(tr(t.lang, "b_close"), "x")]])


def list_view(db, t: Teacher):
    rows = []
    for e, s in ts.entries(db, t):
        c, j = db.get(ClassGroup, e.class_id), db.get(Subject, e.subject_id)
        rows.append([_b(f"✏️ {_days(t.lang)[e.weekday]} {s.start:%H:%M} · {c.name if c else '?'} · {j.name if j else '?'}", f"te:e:{e.id}")])
    text = tr(t.lang, "te_list" if rows else "te_list_none")
    rows = rows[:90]  # Telegram allows 100 buttons
    return text, InlineKeyboardMarkup(inline_keyboard=rows + [[_b(tr(t.lang, "te_add"), "te:w:0:-:-:-:-")], [_b(tr(t.lang, "b_close"), "x")]])


def entry_view(db, t: Teacher, e):
    s, c, j = db.get(SessionSlot, e.slot_id), db.get(ClassGroup, e.class_id), db.get(Subject, e.subject_id)
    lang, k = t.lang, f"te:w:{e.id}"
    text = f"🗓 {_days(lang)[e.weekday]} · {s.label}\n🏫 {c.faculty.name_en} · Y{c.year} · {c.name}\n📘 {j.name}"
    also = [db.get(ClassGroup, x.class_id).name for x in ts.joint(db, t, e)]
    if also:
        text += "\n" + tr(lang, "te_joint", x=", ".join(also))
    return text, InlineKeyboardMarkup(inline_keyboard=[
        [_b(tr(lang, "te_ch_class"), f"{k}:{e.weekday}:{e.slot_id}:-:-")],
        [_b(tr(lang, "te_ch_sub"), f"{k}:{e.weekday}:{e.slot_id}:{e.class_id}:-")],
        [_b(tr(lang, "te_ch_time"), f"{k}:-:-:{e.class_id}:{e.subject_id}")],
        [_b(tr(lang, "te_remove"), f"te:r:{e.id}")], [_b("⬅", "te:l")]])


def step_view(db, t: Teacher, eid: int, wd: str, slot: str, cls: str, sub: str):
    """Next question of the wizard, or None when everything is chosen."""
    lang, back = t.lang, [_b("⬅", f"te:e:{eid}" if eid else "te:l")]
    if wd == "-":
        rows = [[_b(d, f"te:w:{eid}:{i}:-:{cls}:{sub}")] for i, d in enumerate(_days(lang))]
        return tr(lang, "te_day"), InlineKeyboardMarkup(inline_keyboard=rows + [back])
    if slot == "-":
        rows = [[_b(("👥 " if ts.mine(db, t, int(wd), s.id, {eid}) else "") + s.label, f"te:w:{eid}:{wd}:{s.id}:{cls}:{sub}")]
                for s in ts.slots_for(db, int(wd))]
        return tr(lang, "te_slot"), InlineKeyboardMarkup(inline_keyboard=rows + [back])
    pre = f"te:w:{eid}:{wd}:{slot}"
    if cls == "f":
        rows = [[_b(f.name_en, f"{pre}:f{f.id}:-")] for f in db.scalars(select(Faculty).order_by(Faculty.name_en))
                if ts.classes_for(db, f.id, int(wd), db.get(SessionSlot, int(slot)))]
        return tr(lang, "te_dept"), InlineKeyboardMarkup(inline_keyboard=rows + [back])
    if cls == "-" or cls.startswith("f"):
        fid = t.faculty_id if cls == "-" else int(cls[1:])
        used = ts.taken(db, int(wd), int(slot), {eid})
        rows = [[_b(("⛔ " if c.id in used else "") + f"Y{c.year} · {c.name}", f"{pre}:{c.id}:-")]
                for c in ts.classes_for(db, fid, int(wd), db.get(SessionSlot, int(slot)))[:90]]
        return tr(lang, "te_class"), InlineKeyboardMarkup(inline_keyboard=rows + [[_b(tr(lang, "te_other"), f"{pre}:f:-")], back])
    if sub in ("-", "a"):
        c = db.get(ClassGroup, int(cls))
        rows = [[_b(j.name, f"{pre}:{cls}:{j.id}")] for j in ts.subjects_for(db, c, all_years=sub == "a")[:90]]
        if sub == "-":
            rows.append([_b(tr(lang, "te_all_sub"), f"{pre}:{cls}:a")])
        return tr(lang, "pick_subject"), InlineKeyboardMarkup(inline_keyboard=rows + [back])
    return None


# ------------------------------------------------------------------ handlers
@trouter.callback_query(F.data.startswith("te:"))
async def edit_cb(c: CallbackQuery, state: FSMContext):
    from .main import safe_edit
    from .student import ask_kb
    await state.clear()
    _, what, *a = c.data.split(":")
    with SessionLocal() as db:
        t = _teacher(db, c.from_user.id)
        no = ts.why_not(db, t)
        if no:
            return await c.answer(tr(t.lang if t else "km", no), show_alert=True)
        lang, view, note = t.lang, None, None
        try:
            if what == "i":
                view = info_view(t)
            elif what == "f" and a[0] in ts.FIELDS:
                await state.set_state(TeachS.value)
                await state.update_data(field=a[0])
                old = getattr(t, a[0])
                old = f"{old:%d/%m/%Y}" if a[0] == "dob" and old else old
                text = tr(lang, "ask_photo") if a[0] == "photo" else \
                    tr(lang, "te_ask_dob" if a[0] == "dob" else "te_ask", x=label(a[0], lang), old=old or "—")
                await c.message.answer(text, reply_markup=ask_kb(lang, a[0], skip=False))
                return await c.answer()
            elif what == "l":
                view = list_view(db, t)
            elif what in ("e", "r"):
                e = ts.own_entry(db, t, int(a[0]))
                view = entry_view(db, t, e) if e else list_view(db, t)
                if e and what == "r":
                    view = (view[0] + "\n\n" + tr(lang, "te_sure"), InlineKeyboardMarkup(inline_keyboard=[
                        [_b(tr(lang, "te_remove"), f"te:R:{e.id}")], [_b("⬅", f"te:e:{e.id}")]]))
            elif what == "R":
                r = ts.remove_entry(db, t, int(a[0]))
                note, view = tr(lang, "te_removed" if r == "ok" else r), list_view(db, t)
            elif what == "w":
                eid, wd, slot, cls, sub = int(a[0]), *a[1:5]
                view = step_view(db, t, eid, wd, slot, cls, sub)
                if view is None:
                    r, who = ts.save_entry(db, t, eid, int(wd), int(slot), int(cls), int(sub))
                    note = tr(lang, "te_saved") if r == "ok" else tr(lang, r, x=who) if r == "te_taken" else tr(lang, r)
                    view = list_view(db, t) if r in ("ok", "te_bad", "te_started") else None
        except (ValueError, IndexError, AttributeError):  # button of an old message: class or lesson no longer exists
            db.rollback()
            note, view = tr(lang, "te_bad"), list_view(db, t)
    if view:
        await safe_edit(c.message, *view) if c.message.text else await c.message.answer(view[0], reply_markup=view[1])
    await c.answer(note, show_alert=bool(note))


def _menu(m: Message) -> bool:
    """A menu button, Cancel or a command: not a value."""
    x = m.text or ""
    return x.startswith("/") or any(x == v for lang in T.values() for v in lang.values()
                                    if v not in (tr("en", "g_male"), tr("en", "g_female"), tr("en", "g_other"),
                                                 tr("km", "g_male"), tr("km", "g_female"), tr("km", "g_other")))


@trouter.message(TeachS.value, _menu)
async def leave_edit(m: Message, state: FSMContext):
    await state.clear()
    raise SkipHandler  # the normal handler of that button answers


@trouter.message(TeachS.value)
async def got_value(m: Message, state: FSMContext):
    from .main import download_photo, menu_kb
    field = (await state.get_data()).get("field")
    data = await download_photo(m) if field == "photo" else None
    with SessionLocal() as db:
        t = _teacher(db, m.from_user.id)
        no = ts.why_not(db, t)
        if no or field not in ts.FIELDS:  # closed or verified while they were typing
            await state.clear()
            return await m.answer(tr(t.lang if t else "km", no or "te_bad"), reply_markup=menu_kb(t.lang if t else "km"))
        lang = t.lang
        if field == "photo":
            try:
                value = profiles.save_photo("teacher", t.id, data or b"", t.photo)
            except ValueError:
                return await m.answer(tr(lang, "photo_bad"))
        elif field == "phone" and m.contact:
            value = ts.parse("phone", m.contact.phone_number) if m.contact.user_id == m.from_user.id else None
        else:
            value = ts.parse(field, m.text or "")
        if not value or not ts.set_field(db, t, field, value):
            return await m.answer(tr(lang, "ch_bad", x=label(field, lang)))
        view = info_view(t)
        shown = "✅" if field == "photo" else html.escape(f"{value:%d/%m/%Y}" if field == "dob" else str(value))
    await state.clear()
    await m.answer(tr(lang, "te_done", x=label(field, lang), v=shown), reply_markup=menu_kb(lang))
    await m.answer(view[0], reply_markup=view[1])
