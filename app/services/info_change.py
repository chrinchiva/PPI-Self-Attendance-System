"""Student information changes after registration: the student proposes, an admin approves or rejects.

One InfoFix row per field (`changes` = JSON {field: value}). Nothing is written to the student until it is approved.
A newer proposal for the same field replaces the open one, so an admin can only approve the value shown on screen.
Student ID, name and class are not in FIELDS: those are admin-only (students send a free-text correction instead).
"""
from __future__ import annotations

import html
import json
import re
from datetime import date, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..models import InfoFix, Student
from . import outreach as orc, profiles as prof, sessions as ss

FIELDS = ("gender", "dob", "phone", "parent_name", "parent_phone", "address", "email", "photo")
LABELS = {"gender": orc.L["gender"], "dob": orc.L["dob"], "phone": orc.L["phone"], "parent_name": orc.L["parent"],
          "parent_phone": orc.L["pphone"], "address": orc.L["address"], "email": orc.L["email"], "photo": ("Photo", "រូបថត")}


def label(field: str, lang: str = "en") -> str:
    return LABELS[field][1 if lang == "km" else 0]


def locked(st: Student) -> bool:
    """A sample student stays editable until an admin verifies it. Others: registration finished or information confirmed: filled fields can only change through an approved request."""
    return not st.seat and bool(st.registered_at or st.verified_at)


def parse_value(field: str, text: str) -> str | None:
    """Student's text -> stored string (dates as ISO); None = not valid."""
    s = (text or "").strip()
    if not s:
        return None
    if field == "gender":
        return prof.gender(s) or prof.gender(re.sub(r"^\W+", "", s))
    if field == "dob":
        d = prof.parse_day(s)
        return d.isoformat() if d and d < ss.now_local().date() else None
    if field in ("phone", "parent_phone"):
        digits = "".join(ch for ch in s if ch.isdigit() or ch == "+")
        return digits if 8 <= len(digits.lstrip("+")) <= 15 else None
    if field == "email":
        return s if len(s) <= 120 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", s) else None
    return s[:{"parent_name": 120, "address": 250}[field]]


def show(field: str, value, lang: str = "en") -> str:
    """Readable value for messages and the admin page."""
    if not value:
        return "—"
    if field == "dob":
        return f"{(value if isinstance(value, date) else date.fromisoformat(str(value))):%d/%m/%Y}"
    if field == "gender":
        g = prof.GENDERS.get(value)
        return g[1 if lang == "km" else 0] if g else str(value)
    return str(value)


def changes(fx: InfoFix) -> dict[str, str]:
    """{} for free-text corrections."""
    try:
        d = json.loads(fx.changes or "{}")
    except ValueError:
        return {}
    return {k: v for k, v in d.items() if k in FIELDS and v}


def _drop_photo(fx: InfoFix) -> None:
    prof.delete_photo(changes(fx).get("photo"))


def _current(st: Student, field: str) -> str:
    v = getattr(st, field)
    return v.isoformat() if isinstance(v, date) else str(v or "")


def propose(db: Session, st: Student, field: str, value: str, now: datetime | None = None) -> InfoFix | None:
    """Store a request and tell the admins. None = same as the stored value (nothing to do)."""
    if field not in FIELDS or not value:
        raise ValueError("unknown field or empty value")
    if st.admin_locked:
        raise PermissionError("verified by an admin")
    if field != "photo" and _current(st, field) == value:
        return None
    for old in db.scalars(select(InfoFix).where(InfoFix.kind == "student", InfoFix.person_id == st.id,
                                                InfoFix.status == "open", InfoFix.changes.is_not(None))):
        if field in changes(old):
            old.status = "replaced"
            _drop_photo(old)
    text = "Photo: new photo" if field == "photo" else \
        f"{label(field)}: {show(field, getattr(st, field))} → {show(field, value)}"
    fx = InfoFix(kind="student", person_id=st.id, text=text, changes=json.dumps({field: value}, ensure_ascii=False),
                 created_at=now or ss.now_local())
    db.add(fx)
    from .telegram_send import admin_chat_ids
    for _, cid in admin_chat_ids(db):
        orc.queue(db, cid, f"✏️ <b>Change request</b>\n{html.escape(st.name)} ({html.escape(st.student_code)}):\n"
                           f"{html.escape(text)}\n\nApprove or reject on the dashboard: Verify Info → Corrections.", ref="fix")
    db.commit()
    return fx


def _claim(db: Session, fx: InfoFix, status: str, by: str, now: datetime) -> bool:
    """open -> status exactly once (double click / two admins)."""
    n = db.execute(update(InfoFix).where(InfoFix.id == fx.id, InfoFix.status == "open")
                   .values(status=status, done_by=by, done_at=now)).rowcount
    db.refresh(fx)
    return n == 1


def approve(db: Session, fx: InfoFix, by: str, now: datetime | None = None) -> bool:
    """Apply the change. Verified is cleared (see models) and the student is asked to confirm the new information."""
    ch, st = changes(fx), db.get(Student, fx.person_id)
    if fx.kind != "student" or not ch or st is None:
        return False
    new_photo = ch.get("photo")
    if new_photo and not prof.photo_file(new_photo):
        return False
    now = now or ss.now_local()
    if not _claim(db, fx, "done", by, now):
        return False
    old_photo = st.photo
    for k, v in ch.items():
        setattr(st, k, date.fromisoformat(v) if k == "dob" else v)
    if st.telegram_id:
        head = {"en": "✅ Your change was approved", "km": "✅ សំណើកែព័ត៌មានរបស់អ្នកត្រូវបានយល់ព្រម"}[orc._lang(st)]
        orc.queue(db, st.telegram_id, f"{head}: {_names(ch, st)}", ref="fix")
    db.commit()
    if new_photo and old_photo != new_photo:
        prof.delete_photo(old_photo)
    if st.telegram_id and set(ch) - {"photo"} and not st.admin_locked:
        orc.ask_verify(db, [("student", st)], now)
    return True


def reject(db: Session, fx: InfoFix, by: str, reason: str = "", now: datetime | None = None) -> bool:
    ch = changes(fx)
    if not ch or not _claim(db, fx, "rejected", by, now or ss.now_local()):
        return False
    fx.reply = reason.strip()[:300] or None
    st = db.get(Student, fx.person_id)
    if st is not None and st.telegram_id:
        km = orc._lang(st) == "km"
        msg = ("❌ សំណើកែព័ត៌មានមិនត្រូវបានយល់ព្រម" if km else "❌ Your change was not approved") + f": {_names(ch, st)}"
        if fx.reply:
            msg += ("\nមូលហេតុ៖ " if km else "\nReason: ") + html.escape(fx.reply)
        orc.queue(db, st.telegram_id, msg, ref="fix")
    db.commit()
    _drop_photo(fx)
    return True


def _names(ch: dict, st: Student) -> str:
    return ", ".join(label(k, orc._lang(st)) for k in ch)


def pending(db: Session, st: Student) -> dict[str, str]:
    """Open requests of this student: {field: proposed value}."""
    out = {}
    for fx in db.scalars(select(InfoFix).where(InfoFix.kind == "student", InfoFix.person_id == st.id,
                                               InfoFix.status == "open")):
        out.update(changes(fx))
    return out


def purge_people(db: Session, kind: str, ids: list[int]) -> None:
    """Person deleted: drop their requests too - SQLite can reuse the id for somebody else."""
    for fx in db.scalars(select(InfoFix).where(InfoFix.kind == kind, InfoFix.person_id.in_(ids))).all():
        if fx.status == "open":
            _drop_photo(fx)
        db.delete(fx)
    db.flush()
