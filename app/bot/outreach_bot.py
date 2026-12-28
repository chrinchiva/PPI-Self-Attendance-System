"""Bot side of outreach: ✅/✏️ verify buttons, correction text, 📅 Events button, and the outbox sender job."""
import asyncio
import html
import json
import logging
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy import select

from ..config import config
from ..db import SessionLocal
from ..models import Outbox, Student, Teacher
from ..services import outreach as orc
from .i18n import tr, all_langs

orouter = Router()
log = logging.getLogger("ppi.bot.outreach")


class FixS(StatesGroup):
    text = State()


def _person(db, tg_id: int):
    t = db.scalar(select(Teacher).where(Teacher.telegram_id == tg_id))
    if t:
        return "teacher", t
    s = db.scalar(select(Student).where(Student.telegram_id == tg_id))
    return ("student", s) if s else (None, None)


@orouter.callback_query(F.data.startswith("vf:"))
async def verify_cb(c: CallbackQuery, state: FSMContext):
    try:
        _, what, kind, pid = c.data.split(":")
        pid = int(pid)
    except ValueError:
        return await c.answer()
    with SessionLocal() as db:
        k, p = _person(db, c.from_user.id)
        lang = p.lang if p else "km"
        if p is None or p.id != pid or (k or " ")[0] != kind:
            return await c.answer(tr(lang, "vf_not_you"), show_alert=True)
        if what == "ok":
            orc.confirm(db, kind, pid, c.from_user.id)
    if what == "ok":
        try:
            await c.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await c.message.answer(tr(lang, "vf_thanks"))
    else:
        await state.set_state(FixS.text)
        await state.update_data(kind=kind, pid=pid)
        await c.message.answer(tr(lang, "vf_ask_fix"))
    await c.answer()


@orouter.message(FixS.text, F.text)
async def fix_text(m: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    with SessionLocal() as db:
        k, p = _person(db, m.from_user.id)
        lang = p.lang if p else "km"
        if m.text.startswith("/") or m.text in all_langs("b_cancel"):
            return await m.answer(tr(lang, "cancelled"))
        fx = orc.report_fix(db, data.get("kind", ""), int(data.get("pid") or 0), m.from_user.id, m.text)
    await m.answer(tr(lang, "vf_fix_ok" if fx else "vf_not_you"))


@orouter.message(F.text.in_(all_langs("b_events")))
async def events(m: Message):
    with SessionLocal() as db:
        k, p = _person(db, m.from_user.id)
        if p is None:
            return
        lang = p.lang
        evs, anns = orc.for_person(db, k, p)
        lines = [tr(lang, "ev_head")]
        for e in evs[:15]:
            when = f"{e.start:%d/%m}" + (f"–{e.end:%d/%m}" if e.end and e.end != e.start else "")
            lines.append(f"• {when} <b>{html.escape(e.name)}</b>" + (f" — {html.escape(e.note)}" if e.note else ""))
        if not evs:
            lines.append(tr(lang, "ev_none"))
        if anns:
            lines += ["", tr(lang, "ann_head")]
            for a in anns:
                lines.append(f"• {a.created_at:%d/%m} <b>{html.escape(a.title)}</b>"
                             + (f" (📅 {a.event_day:%d/%m/%Y})" if a.event_day else ""))
    await m.answer("\n".join(lines), parse_mode="HTML")


# ------------------------------------------------------------------ outbox sender
async def flush_outbox(bot: Bot, batch: int = 60):
    """Send queued messages (~20 per second, below Telegram's limit). Called every few seconds."""
    def take():
        with SessionLocal() as db:
            return [(o.id, o.chat_id, o.text, o.markup) for o in db.scalars(
                select(Outbox).where(Outbox.status == "queued").order_by(Outbox.id).limit(batch))]
    rows = await asyncio.to_thread(take)
    done: list[tuple[int, str, str | None]] = []
    for oid, chat, text, markup in rows:
        kb = InlineKeyboardMarkup.model_validate(json.loads(markup)) if markup else None
        try:
            await bot.send_message(chat, text, parse_mode="HTML", reply_markup=kb)
            done.append((oid, "sent", None))
        except TelegramRetryAfter as e:  # flood limit: stop now, the rest stays queued
            log.info("outbox: retry after %s s", e.retry_after)
            break
        except (TelegramForbiddenError, TelegramBadRequest) as e:  # blocked the bot / chat gone
            done.append((oid, "failed", str(e)[:200]))
        except Exception as e:
            log.exception("outbox send failed")
            done.append((oid, "failed", f"{e.__class__.__name__}"[:200]))
        await asyncio.sleep(0.05)
    if done:
        def save():
            with SessionLocal() as db:
                now = datetime.now(config.tz).replace(tzinfo=None)
                for oid, st, err in done:
                    o = db.get(Outbox, oid)
                    if o:
                        o.status, o.error, o.sent_at = st, err, now
                db.commit()
        await asyncio.to_thread(save)
