"""Sample students ("seats"): numbered QR cards made before the real student list exists.

1. admin creates N seats for a class (Student 1..N) and prints their QR cards;
2. a real student scans a card, replaces the sample name / ID with their own information and sends it;
3. an admin verifies: Student.seat becomes "" and from then on the student cannot change the information.

Student.seat: "" = normal student, "open" = sample card (free, or being filled in), "sent" = waiting for the admin.
A seat nobody has scanned is not a person: it is left out of attendance and of student counts (models.is_real_student).
"""
from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import ClassGroup, Student, is_free_card
from . import outreach as orc, profiles as prof, sessions as ss, student_self as ssf

MAX_PER_CLASS = 200  # free cards in one class
CODE = "SMP-"
_NAME = re.compile(r"Student \d+")


def sample_name(st: Student) -> bool:
    return bool(_NAME.fullmatch(st.name or ""))


def sample_code(st: Student) -> bool:
    return (st.student_code or "").upper().startswith(CODE)


def missing(st: Student) -> list[str]:
    """What must be filled in before the student can send it. The student ID may stay open: not everyone knows it."""
    return (["name"] if sample_name(st) else []) + prof.student_missing(st)


def free_count(db: Session, class_id: int) -> int:
    return db.scalar(select(func.count()).select_from(Student).where(
        Student.class_id == class_id, is_free_card())) or 0


def _add(db: Session, class_id: int, no: int) -> Student:
    code, k = f"{CODE}{class_id}-{no:03d}", 1
    while db.scalar(select(Student.id).where(Student.student_code == code)):  # e.g. the seat moved here from another class
        k += 1
        code = f"{CODE}{class_id}-{no:03d}-{k}"
    st = Student(student_code=code, name=f"Student {no}", class_id=class_id, seat="open", seat_no=no, invite_token=ssf.new_token())
    db.add(st)
    db.flush()
    return st


def create(db: Session, class_id: int, n: int) -> int:
    """Add n cards; numbers continue after the highest one ever used in the class, so printed cards stay unique."""
    c = db.get(ClassGroup, class_id)
    if c is None or not c.active:
        return 0
    n = max(0, min(n, MAX_PER_CLASS - free_count(db, class_id)))
    last = db.scalar(select(func.max(Student.seat_no)).where(Student.class_id == class_id)) or 0
    for i in range(1, n + 1):
        _add(db, class_id, last + i)
    db.commit()
    return n


def delete_free(db: Session, class_id: int) -> int:
    """Remove the cards nobody has scanned."""
    from . import purge
    ids = list(db.scalars(select(Student.id).where(Student.class_id == class_id, is_free_card())))
    for i in ids:
        purge.delete(db, "student", i)
    db.commit()
    return len(ids)


# ------------------------------------------------------------------ student (Telegram)
def clean_name(text: str) -> str | None:
    s = " ".join((text or "").split())
    ok = 2 <= len(s) <= 120 and not s.startswith("/") and not re.search(r"\d", s) and sum(ch.isalpha() for ch in s) >= 2
    return s if ok else None


def set_code(db: Session, st: Student, text: str) -> str:
    """ok | code_bad | code_used"""
    s = "".join((text or "").split())
    if not 2 <= len(s) <= 30 or s.startswith("/") or s.upper().startswith(CODE) or not re.search(r"\d", s):
        return "code_bad"
    if db.scalar(select(Student.id).where(func.lower(Student.student_code) == s.lower(), Student.id != st.id)):
        return "code_used"
    st.student_code = s
    try:
        db.commit()
    except IntegrityError:  # two students at the same moment
        db.rollback()
        return "code_used"
    return "ok"


def send(db: Session, st: Student) -> bool:
    """Student: everything is filled in, please verify."""
    if not st.seat or missing(st):
        return False
    first = not waiting(db)
    st.seat, st.seat_sent_at = "sent", ss.now_local()
    if first:  # one note when the list starts, not one per student
        from .telegram_send import admin_chat_ids
        for _, cid in admin_chat_ids(db):
            orc.queue(db, cid, f"🪪 <b>New student to verify</b>\n{html.escape(st.name)}\n\n"
                               "Check them on the dashboard: Classes → Sample students & QR.", ref="seat")
    db.commit()
    return True


# ------------------------------------------------------------------ admin
def waiting(db: Session) -> list[Student]:
    return list(db.scalars(select(Student).where(Student.seat == "sent", Student.status == "active")
                           .order_by(Student.class_id, Student.seat_no)))


def filling(db: Session) -> list[Student]:
    return list(db.scalars(select(Student).where(Student.seat == "open", ~is_free_card(),
                                                 Student.status == "active").order_by(Student.class_id, Student.seat_no)))


def fingerprint(st: Student) -> str:
    """Changes when the student edits anything: the admin can only verify what was on the screen."""
    v = [st.student_code, st.name, st.gender, st.dob, st.phone, st.email, st.address, st.parent_name, st.parent_phone, st.photo]
    return hashlib.sha256(repr([str(x or "") for x in v]).encode()).hexdigest()[:16]


def verify(db: Session, st: Student, now: datetime | None = None) -> bool:
    """Admin checked the information (sample or normal student): from now on only admins can change it."""
    if st.admin_locked or (st.seat and sample_name(st)):
        return False
    now = now or ss.now_local()
    st.seat, st.locked_at, st.verified_at, st.registered_at = "", now, now, st.registered_at or now
    if not st.telegram_id:
        db.commit()
        return True
    km = st.lang == "km"
    orc.queue(db, st.telegram_id, ("✅ អ្នកគ្រប់គ្រងបានផ្ទៀងផ្ទាត់ព័ត៌មានរបស់អ្នកហើយ។ 🔒 អ្នកមិនអាចកែដោយខ្លួនឯងទៀតទេ។" if km else
                                   "✅ The admin verified your information. 🔒 You can no longer change it yourself.")
              + f"\n\n<b>{html.escape(st.name)}</b> ({html.escape(st.student_code)})", ref="seat")
    db.commit()
    return True


def unlock(db: Session, st: Student) -> bool:
    """Let the student correct their information again; an admin must verify it afterwards."""
    if not st.admin_locked:
        return False
    st.locked_at = st.verified_at = None
    if st.seat_no:
        st.seat = "open"  # sample card: editable again
    if st.telegram_id:
        orc.queue(db, st.telegram_id, "🔓 អ្នកអាចកែព័ត៌មានរបស់អ្នកបានម្តងទៀត៖ 👤 ព័ត៌មានខ្ញុំ" if st.lang == "km" else
                  "🔓 You can correct your information again: 👤 My profile", ref="seat")
    db.commit()
    return True


def send_back(db: Session, st: Student, reason: str = "") -> bool:
    """Something is wrong: the student corrects it and sends it again."""
    if st.seat != "sent" or not st.telegram_id:
        return False
    st.seat = "open"
    km = st.lang == "km"
    msg = "✏️ សូមកែព័ត៌មានរបស់អ្នក ហើយផ្ញើម្តងទៀត៖ 👤 ព័ត៌មានខ្ញុំ" if km else \
        "✏️ Please correct your information and send it again: 👤 My profile"
    if reason.strip():
        msg += ("\nមូលហេតុ៖ " if km else "\nReason: ") + html.escape(reason.strip()[:300])
    orc.queue(db, st.telegram_id, msg, ref="seat")
    db.commit()
    return True


def clear(db: Session, st: Student) -> Student | None:
    """Wrong person used the card: forget everything they entered and make the same number free again (new QR)."""
    from . import purge
    if not st.seat:
        return None
    cid, no = st.class_id, st.seat_no or 0
    ssf.reset_qr(db, st)  # unlinks the phone
    purge.delete(db, "student", st.id)
    db.flush()
    new = _add(db, cid, no)
    db.commit()
    return new


def overview(db: Session) -> list[dict]:
    from .rollover import active_classes, active_counts
    real, n = active_counts(db), {}
    for cid, seat, free, k in db.execute(select(Student.class_id, Student.seat, is_free_card(), func.count())
                                         .where(Student.seat != "", Student.status == "active")
                                         .group_by(Student.class_id, Student.seat, is_free_card())):
        d = n.setdefault(cid, {"free": 0, "filling": 0, "waiting": 0})
        d["free" if free else "waiting" if seat == "sent" else "filling"] += k
    return [{"c": c, "real": real.get(c.id, 0), **n.get(c.id, {"free": 0, "filling": 0, "waiting": 0})} for c in active_classes(db)]
