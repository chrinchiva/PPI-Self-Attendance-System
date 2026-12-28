"""Seed: 8 faculties, 2 teachers each, 1 class + 1 subject each, campus, session slots, demo timetable."""
import re
import secrets
from sqlalchemy import select
from .config import config
from .db import SessionLocal, init_db
from .models import Faculty, Teacher, ClassGroup, Subject, Campus, TimetableEntry, SessionSlot, Student, Setting
from .services.sessions import seed_slots
from .services import sessions as ss

FACULTIES = [("Civil Engineering", "វិស្វកម្មសំណង់ស៊ីវិល"), ("Electricity", "អគ្គិសនី"),
             ("Electronic", "អេឡិចត្រូនិច"), ("IT", "ព័ត៌មានវិទ្យា"), ("Mechatronic", "មេកាត្រូនិច"),
             ("Management", "គ្រប់គ្រង"), ("Accountant", "គណនេយ្យ"), ("Business", "អាជីវកម្ម")]


def backfill_invites(db):
    """Every teacher that is not linked to Telegram yet gets a personal invite token."""
    n = 0
    for t in db.scalars(select(Teacher).where(Teacher.telegram_id.is_(None), Teacher.invite_token.is_(None))):
        t.invite_token = secrets.token_urlsafe(9)
        n += 1
    if n:
        db.commit()


def backfill_students(db):
    n = 0
    for st in db.scalars(select(Student).where(Student.telegram_id.is_(None), Student.invite_token.is_(None))):
        st.invite_token = secrets.token_urlsafe(9)
        n += 1
    if n:
        db.commit()


def backfill_years(db):
    """One-time: older classes had the year only inside their name ('Year 2 Group A')."""
    if db.get(Setting, "migr_class_year"):
        return
    for c in db.scalars(select(ClassGroup)):
        m = re.search(r"\b(?:year|y)\s*([1-6])\b", c.name, re.I)
        if m:
            c.year = int(m.group(1))
    db.add(Setting(key="migr_class_year", value="1"))
    db.commit()


def seed(db=None, demo: bool = True):
    own = db is None
    db = db or SessionLocal()
    if db.scalar(select(Faculty).limit(1)):
        backfill_invites(db)
        backfill_students(db)
        backfill_years(db)
        ss.ensure_weekend_slots(db)
        if own:
            db.close()
        return
    db.add(Campus(name=config.campus_name, lat=config.campus_lat, lng=config.campus_lng,
                  radius_m=config.campus_radius_m))
    seed_slots(db)
    slots = list(db.scalars(select(SessionSlot).order_by(SessionSlot.start)))
    for i, (en, km) in enumerate(FACULTIES, 1):
        f = Faculty(name_en=en, name_km=km)
        db.add(f)
        db.flush()
        cls = ClassGroup(faculty_id=f.id, name="Group A", year=2)
        sub = Subject(faculty_id=f.id, name=f"{en} Fundamentals", year=2)
        db.add_all([cls, sub])
        db.flush()
        for j in (1, 2):
            t = Teacher(teacher_code=f"T{i:02d}{j}", name=f"{en} Teacher {j}", faculty_id=f.id, invite_token=secrets.token_urlsafe(9))
            db.add(t)
            db.flush()
            if demo:
                for wd in range(0, 5):
                    db.add(TimetableEntry(weekday=wd, slot_id=slots[(j - 1) % len(slots)].id,
                                          class_id=cls.id, subject_id=sub.id, teacher_id=t.id))
    db.commit()
    ss.ensure_weekend_slots(db)
    if own:
        db.close()


if __name__ == "__main__":
    init_db()
    seed()
    print("Seeded.")
