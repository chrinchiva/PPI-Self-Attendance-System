"""Reach teachers and students through the bot: verify their information, announcements / school events.

Messages are queued in the Outbox table and sent by the bot process (flush every few seconds, Telegram rate limit
respected). The web page never waits for Telegram, and nothing is lost while the bot is offline.
"""
from __future__ import annotations

import html
import json
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import is_real_student
from ..models import Announcement, ClassGroup, Faculty, InfoFix, Outbox, Student, Teacher
from . import profiles as prof, sessions as ss

AUDIENCES = ("all", "teachers", "students", "heads")  # + faculty:<id>, class:<id>, tfaculty:<id> (teachers of a faculty)

L = {  # field labels: (en, km)
    "code_t": ("Teacher ID", "អត្តលេខគ្រូ"), "code_s": ("Student ID", "អត្តលេខសិស្ស"), "name": ("Name", "ឈ្មោះ"),
    "name_km": ("Khmer name", "ឈ្មោះខ្មែរ"), "faculty": ("Faculty / unit", "ដេប៉ាតឺម៉ង់ / ផ្នែក"), "cls": ("Class", "ថ្នាក់"),
    "position": ("Position", "តួនាទី"), "gender": ("Gender", "ភេទ"), "dob": ("Date of birth", "ថ្ងៃខែឆ្នាំកំណើត"),
    "phone": ("Phone", "ទូរស័ព្ទ"), "email": ("Email", "អ៊ីមែល"), "degree": ("Degree", "កម្រិតវប្បធម៌"),
    "specialty": ("Specialty", "ជំនាញ"), "hire": ("Hire date", "ថ្ងៃចូលបម្រើការងារ"), "address": ("Address", "អាសយដ្ឋាន"),
    "parent": ("Parent / guardian", "ឪពុកម្តាយ / អាណាព្យាបាល"), "pphone": ("Parent phone", "ទូរស័ព្ទឪពុកម្តាយ"),
}
TXT = {
    "en": {"head": "🪪 <b>Please check your information</b>", "q": "Is everything correct?", "ok": "✅ Correct",
           "fix": "✏️ Something is wrong", "none": "—", "ann": "📢", "when": "📅"},
    "km": {"head": "🪪 <b>សូមពិនិត្យព័ត៌មានរបស់អ្នក</b>", "q": "តើព័ត៌មានទាំងអស់ត្រឹមត្រូវទេ?", "ok": "✅ ត្រឹមត្រូវ",
           "fix": "✏️ មានកំហុស", "none": "—", "ann": "📢", "when": "📅"},
}


def _lang(p) -> str:
    return "en" if getattr(p, "lang", "km") == "en" else "km"


def _d(v) -> str | None:
    return v.strftime("%d/%m/%Y") if v else None


def info_rows(db: Session, kind: str, p) -> list[tuple[str, str | None]]:
    """(label key, value) of the information a person can verify."""
    g = prof.GENDERS.get(p.gender or "")
    gl = (g[1] if _lang(p) == "km" else g[0]) if g else None
    if kind == "teacher":
        f = db.get(Faculty, p.faculty_id)
        return [("code_t", p.teacher_code), ("name", p.name), ("name_km", p.name_km),
                ("faculty", f.name_km if f and _lang(p) == "km" and f.name_km else (f.name_en if f else None)),
                ("position", p.position), ("gender", gl), ("dob", _d(p.dob)), ("phone", p.phone), ("email", p.email),
                ("degree", p.degree), ("specialty", p.specialty), ("hire", _d(p.hire_date))]
    c = db.get(ClassGroup, p.class_id)
    return [("code_s", p.student_code), ("name", p.name),
            ("cls", f"{c.faculty.name_en} · Year {c.year} · {c.name}" if c else None), ("gender", gl), ("dob", _d(p.dob)),
            ("phone", p.phone), ("parent", p.parent_name), ("pphone", p.parent_phone), ("address", p.address),
            ("email", p.email)]


def verify_text(db: Session, kind: str, p) -> str:
    lg = _lang(p)
    i = 1 if lg == "km" else 0
    lines = [TXT[lg]["head"], ""]
    for k, v in info_rows(db, kind, p):
        lines.append(f"• {L[k][i]}: <b>{html.escape(str(v))}</b>" if v else f"• {L[k][i]}: {TXT[lg]['none']}")
    lines += ["", TXT[lg]["q"]]
    return "\n".join(lines)


def verify_markup(kind: str, p) -> str:
    k, lg = kind[0], _lang(p)
    return json.dumps({"inline_keyboard": [[{"text": TXT[lg]["ok"], "callback_data": f"vf:ok:{k}:{p.id}"},
                                            {"text": TXT[lg]["fix"], "callback_data": f"vf:fix:{k}:{p.id}"}]]})


def queue(db: Session, chat_id: int, text: str, markup: str | None = None, ref: str = "") -> Outbox:
    o = Outbox(chat_id=chat_id, text=text[:4096], markup=markup, ref=ref[:30], created_at=ss.now_local(), status="queued")
    db.add(o)
    return o


# ------------------------------------------------------------------ who
def linked_teachers(db: Session, faculty_id: int | None = None, heads_only: bool = False) -> list[Teacher]:
    q = select(Teacher).where(Teacher.telegram_id.is_not(None), Teacher.status == "approved")
    if faculty_id:
        q = q.where(Teacher.faculty_id == faculty_id)
    if heads_only:
        q = q.where(Teacher.role.in_(["head", "admin", "superadmin"]))
    return list(db.scalars(q.order_by(Teacher.name)))


def linked_students(db: Session, faculty_id: int | None = None, class_id: int | None = None) -> list[Student]:
    q = select(Student).join(ClassGroup, ClassGroup.id == Student.class_id).where(
        Student.telegram_id.is_not(None), Student.status == "active", ClassGroup.active.is_(True))
    if class_id:
        q = q.where(Student.class_id == class_id)
    if faculty_id:
        q = q.where(ClassGroup.faculty_id == faculty_id)
    return list(db.scalars(q.order_by(Student.name)))


def audience_people(db: Session, audience: str) -> list[tuple[str, object]]:
    kind, _, arg = audience.partition(":")
    n = int(arg) if arg.isdigit() else 0
    if kind == "teachers":
        return [("teacher", t) for t in linked_teachers(db)]
    if kind == "heads":
        return [("teacher", t) for t in linked_teachers(db, heads_only=True)]
    if kind == "students":
        return [("student", s) for s in linked_students(db)]
    if kind == "tfaculty" and n:
        return [("teacher", t) for t in linked_teachers(db, faculty_id=n)]
    if kind == "faculty" and n:
        return [("teacher", t) for t in linked_teachers(db, faculty_id=n)] + [("student", s) for s in linked_students(db, faculty_id=n)]
    if kind == "class" and n:
        return [("student", s) for s in linked_students(db, class_id=n)]
    if kind == "all":
        return [("teacher", t) for t in linked_teachers(db)] + [("student", s) for s in linked_students(db)]
    return []


def audience_label(db: Session, audience: str) -> str:
    kind, _, arg = audience.partition(":")
    n = int(arg) if arg.isdigit() else 0
    if kind == "faculty":
        f = db.get(Faculty, n)
        return f"Faculty {f.name_en if f else n} (teachers + students)"
    if kind == "tfaculty":
        f = db.get(Faculty, n)
        return f"Teachers of {f.name_en if f else n}"
    if kind == "class":
        c = db.get(ClassGroup, n)
        return f"Class {c.faculty.name_en} · Y{c.year} · {c.name}" if c else f"Class {n}"
    return {"all": "Everyone (teachers + students)", "teachers": "All teachers", "students": "All students",
            "heads": "Heads and admins"}.get(kind, audience)


# ------------------------------------------------------------------ verify
def ask_verify(db: Session, people: list[tuple[str, object]], now: datetime | None = None) -> int:
    now = now or ss.now_local()
    n = 0
    for kind, p in people:
        if not p.telegram_id:
            continue
        queue(db, p.telegram_id, verify_text(db, kind, p), verify_markup(kind, p), ref="verify")
        p.verify_asked_at = now
        n += 1
    db.commit()
    return n


def verify_targets(db: Session, who: str, only_unverified: bool = True) -> list[tuple[str, object]]:
    """who: teachers | students | faculty:<id> | class:<id> | teacher:<id> | student:<id>."""
    kind, _, arg = who.partition(":")
    n = int(arg) if arg.isdigit() else 0
    if kind == "teacher":
        t = db.get(Teacher, n)
        return [("teacher", t)] if t and t.telegram_id else []
    if kind == "student":
        s = db.get(Student, n)
        return [("student", s)] if s and s.telegram_id and not s.admin_locked else []
    people = audience_people(db, who)
    return [(k, p) for k, p in people if not (only_unverified and p.verified_at)
            and not getattr(p, "seat", "") and not getattr(p, "admin_locked", False)]  # these are verified by the admin


def confirm(db: Session, kind: str, pid: int, tg_id: int, now: datetime | None = None):
    """Person pressed ✅. Only the linked owner may confirm. Returns the person or None."""
    p = db.get(Teacher if kind == "t" else Student, pid)
    if p is None or p.telegram_id != tg_id:
        return None
    if getattr(p, "admin_locked", False):
        return p  # already final
    p.verified_at = now or ss.now_local()
    db.commit()
    return p


def report_fix(db: Session, kind: str, pid: int, tg_id: int, text: str, now: datetime | None = None) -> InfoFix | None:
    """Person said something is wrong; store it, clear 'verified', tell the admins."""
    model = Teacher if kind == "t" else Student
    p = db.get(model, pid)
    if p is None or p.telegram_id != tg_id or not text.strip() or getattr(p, "admin_locked", False):
        return None
    now = now or ss.now_local()
    fx = InfoFix(kind="teacher" if kind == "t" else "student", person_id=pid, text=text.strip()[:2000], created_at=now)
    p.verified_at = None
    db.add(fx)
    code = p.teacher_code if kind == "t" else p.student_code
    from .telegram_send import admin_chat_ids
    for _, cid in admin_chat_ids(db):
        queue(db, cid, f"✏️ <b>Correction request</b>\n{html.escape(p.name)} ({html.escape(code)}, {fx.kind}):\n"
                       f"{html.escape(fx.text)}\n\nFix it on the dashboard: Verify & News → Corrections.", ref="fix")
    db.commit()
    return fx


def verify_stats(db: Session) -> dict:
    def one(model, extra=()):
        base = select(func.count()).select_from(model).where(*extra)
        return {"total": db.scalar(base) or 0,
                "linked": db.scalar(base.where(model.telegram_id.is_not(None))) or 0,
                "asked": db.scalar(base.where(model.verify_asked_at.is_not(None))) or 0,
                "verified": db.scalar(base.where(model.verified_at.is_not(None))) or 0}
    return {"teachers": one(Teacher), "students": one(Student, (Student.status == "active", is_real_student())),
            "fixes_open": db.scalar(select(func.count()).select_from(InfoFix).where(InfoFix.status == "open")) or 0}


def fixes(db: Session, status: str = "open") -> list[dict]:
    from . import info_change
    out = []
    q = select(InfoFix).order_by(InfoFix.created_at.desc())
    if status == "done":  # handled: approved, fixed or rejected
        q = q.where(InfoFix.status.in_(["done", "rejected"]))
    elif status != "all":
        q = q.where(InfoFix.status == status)
    for fx in db.scalars(q.limit(300)):
        p = db.get(Teacher if fx.kind == "teacher" else Student, fx.person_id)
        ch = info_change.changes(fx)
        out.append({"f": fx, "p": p, "photo": ch.get("photo"), "proposed": bool(ch), "url": (f"/teachers/{fx.person_id}" if fx.kind == "teacher" else f"/students/{fx.person_id}")})
    return out


# ------------------------------------------------------------------ announcements
def announcement_text(a: Announcement, lang: str = "km") -> str:
    lines = [f"📢 <b>{html.escape(a.title)}</b>"]
    if a.event_day:
        lines.append(f"📅 {a.event_day:%d/%m/%Y}")
    if a.body:
        lines += ["", html.escape(a.body)]
    return "\n".join(lines)


def announce(db: Session, title: str, body: str, audience: str, event_day: date | None = None, by: str = "",
             now: datetime | None = None) -> Announcement:
    now = now or ss.now_local()
    a = Announcement(title=title.strip()[:150], body=(body or "").strip()[:3500], audience=audience[:30],
                     event_day=event_day, created_at=now, created_by=by)
    db.add(a)
    db.flush()
    seen = set()
    for _, p in audience_people(db, audience):
        if p.telegram_id in seen:
            continue
        seen.add(p.telegram_id)
        queue(db, p.telegram_id, announcement_text(a, _lang(p)), ref=f"ann:{a.id}")
    a.recipients = len(seen)
    db.commit()
    return a


def announcement_rows(db: Session, limit: int = 50) -> list[dict]:
    out = []
    for a in db.scalars(select(Announcement).order_by(Announcement.created_at.desc()).limit(limit)):
        st = dict(db.execute(select(Outbox.status, func.count()).where(Outbox.ref == f"ann:{a.id}").group_by(Outbox.status)).all())
        out.append({"a": a, "who": audience_label(db, a.audience), "sent": st.get("sent", 0), "queued": st.get("queued", 0),
                    "failed": st.get("failed", 0)})
    return out


def for_person(db: Session, kind: str, p, days: int = 60, today: date | None = None) -> tuple[list, list]:
    """Upcoming calendar events + recent announcements that reached this person (bot 📅 Events button)."""
    today = today or ss.now_local().date()
    fid = p.faculty_id if kind == "teacher" else (db.get(ClassGroup, p.class_id).faculty_id if p.class_id else None)
    events = ss.calendar_events(db, today, today + timedelta(days=days), fid)
    anns = []
    if p.telegram_id:
        refs = db.scalars(select(Outbox.ref).where(Outbox.chat_id == p.telegram_id, Outbox.ref.like("ann:%")))
        ids = {int(r[4:]) for r in refs if r[4:].isdigit()}
        since = datetime.combine(today - timedelta(days=30), datetime.min.time())
        if ids:
            anns = list(db.scalars(select(Announcement).where(Announcement.id.in_(ids), Announcement.created_at >= since)
                                   .order_by(Announcement.created_at.desc()).limit(5)))
    return events, anns


def outbox_counts(db: Session) -> dict:
    return dict(db.execute(select(Outbox.status, func.count()).group_by(Outbox.status)).all())
