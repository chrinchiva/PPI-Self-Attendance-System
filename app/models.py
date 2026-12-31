"""Database models. All datetimes are stored as naive local time (Asia/Phnom_Penh)."""
from datetime import datetime, date, time
from sqlalchemy import (String, Integer, BigInteger, Float, Boolean, Date, Time, DateTime, Text,
                        ForeignKey, UniqueConstraint, event, inspect, select)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship
from .db import Base


class Faculty(Base):
    __tablename__ = "faculties"
    id: Mapped[int] = mapped_column(primary_key=True)
    name_en: Mapped[str] = mapped_column(String(100), unique=True)
    name_km: Mapped[str] = mapped_column(String(150), default="")
    head_teacher_id: Mapped[int | None] = mapped_column(ForeignKey("teachers.id", use_alter=True), nullable=True)


class Teacher(Base):
    __tablename__ = "teachers"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    name_km: Mapped[str | None] = mapped_column(String(120), nullable=True)  # name in Khmer (v3.5)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # confirmed own info in Telegram
    verify_asked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30))
    faculty_id: Mapped[int] = mapped_column(ForeignKey("faculties.id"))
    telegram_id: Mapped[int | None] = mapped_column(Integer, unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(15), default="unlinked")  # unlinked|pending|approved|blocked
    role: Mapped[str] = mapped_column(String(15), default="teacher")  # teacher|head|admin|superadmin
    lang: Mapped[str] = mapped_column(String(3), default="km")
    invite_token: Mapped[str | None] = mapped_column(String(40), nullable=True)
    notify: Mapped[bool] = mapped_column(Boolean, default=True)  # reminders on/off
    # profile (v3.4)
    gender: Mapped[str | None] = mapped_column(String(10), nullable=True)  # male|female|other
    dob: Mapped[date | None] = mapped_column(Date, nullable=True)
    email: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address: Mapped[str | None] = mapped_column(String(250), nullable=True)
    position: Mapped[str | None] = mapped_column(String(80), nullable=True)  # e.g. Lecturer, Head of department
    degree: Mapped[str | None] = mapped_column(String(80), nullable=True)  # e.g. Master of Engineering
    specialty: Mapped[str | None] = mapped_column(String(150), nullable=True)
    hire_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    photo: Mapped[str | None] = mapped_column(String(80), nullable=True)  # file name in data/photos
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # an admin verified: only admins edit it
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # last own change in Telegram
    faculty: Mapped[Faculty] = relationship(foreign_keys=[faculty_id])

    @property
    def admin_locked(self) -> bool:
        return bool(self.locked_at)


class ClassGroup(Base):
    __tablename__ = "classes"
    id: Mapped[int] = mapped_column(primary_key=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey("faculties.id"))
    name: Mapped[str] = mapped_column(String(80))  # e.g. "Group A"
    shift: Mapped[str] = mapped_column(String(10), default="morning")
    year: Mapped[int] = mapped_column(Integer, default=1)  # study year 1..6
    # new year / semester: old classes are archived (kept for history), never deleted
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    term: Mapped[str | None] = mapped_column(String(20), nullable=True)  # e.g. "2025-2026"
    faculty: Mapped[Faculty] = relationship(foreign_keys=[faculty_id])


class Subject(Base):
    __tablename__ = "subjects"
    id: Mapped[int] = mapped_column(primary_key=True)
    faculty_id: Mapped[int] = mapped_column(ForeignKey("faculties.id"))
    name: Mapped[str] = mapped_column(String(120))
    year: Mapped[int] = mapped_column(Integer, default=0)  # 0 = all years
    code: Mapped[str | None] = mapped_column(String(30), nullable=True)  # e.g. EE101
    name_km: Mapped[str | None] = mapped_column(String(150), nullable=True)
    faculty: Mapped[Faculty] = relationship(foreign_keys=[faculty_id])


class Campus(Base):
    """Geofence point. Multiple campuses supported."""
    __tablename__ = "campuses"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    radius_m: Mapped[float] = mapped_column(Float, default=150)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class SessionSlot(Base):
    """Configurable teaching session (1.5h each by default)."""
    __tablename__ = "session_slots"
    id: Mapped[int] = mapped_column(primary_key=True)
    shift: Mapped[str] = mapped_column(String(10))  # morning|afternoon|evening
    number: Mapped[int] = mapped_column(Integer)  # 1.. within shift
    start: Mapped[time] = mapped_column(Time)
    end: Mapped[time] = mapped_column(Time)
    __table_args__ = (UniqueConstraint("shift", "number"),)

    @property
    def label(self) -> str:
        return f"{self.shift.title()} {self.number} · {self.start:%H:%M}-{self.end:%H:%M}"


class TimetableEntry(Base):
    __tablename__ = "timetable"
    id: Mapped[int] = mapped_column(primary_key=True)
    weekday: Mapped[int] = mapped_column(Integer)  # 0=Mon .. 6=Sun
    slot_id: Mapped[int] = mapped_column(ForeignKey("session_slots.id"))
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"))
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"))
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.id"))
    room: Mapped[str | None] = mapped_column(String(40))


class Holiday(Base):
    __tablename__ = "holidays"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, unique=True)
    name: Mapped[str] = mapped_column(String(120), default="")


class TeacherAttendance(Base):
    __tablename__ = "teacher_attendance"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.id"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("session_slots.id"))
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"))
    subject_id: Mapped[int] = mapped_column(ForeignKey("subjects.id"))
    start_time: Mapped[datetime] = mapped_column(DateTime)
    end_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(15), default="open")  # open|closed|auto_closed
    is_late: Mapped[bool] = mapped_column(Boolean, default=False)
    late_minutes: Mapped[int] = mapped_column(Integer, default=0)
    early_end: Mapped[bool] = mapped_column(Boolean, default=False)
    missing_checkout: Mapped[bool] = mapped_column(Boolean, default=False)
    duration_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    in_lat: Mapped[float | None] = mapped_column(Float)
    in_lng: Mapped[float | None] = mapped_column(Float)
    in_distance_m: Mapped[float | None] = mapped_column(Float)
    in_accuracy_m: Mapped[float | None] = mapped_column(Float)
    out_lat: Mapped[float | None] = mapped_column(Float)
    out_lng: Mapped[float | None] = mapped_column(Float)
    out_distance_m: Mapped[float | None] = mapped_column(Float)
    # double period: one scan covers consecutive sessions of the same class+subject; last slot covered (None = slot_id only)
    end_slot_id: Mapped[int | None] = mapped_column(ForeignKey("session_slots.id"), nullable=True)
    method: Mapped[str] = mapped_column(String(10), default="gps")  # gps|qr|manual
    flags: Mapped[str] = mapped_column(String(200), default="")  # comma list: low_accuracy,same_coords,...
    note: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("teacher_id", "day", "slot_id", name="uq_teacher_day_slot"),)

    @property
    def slots_label(self) -> str:
        """'Morning 1 · 07:00-08:30', or for a double period 'Morning 1+2 · 07:00-10:00'."""
        from sqlalchemy.orm import object_session
        db = object_session(self)
        if db is None:
            return ""
        first = db.get(SessionSlot, self.slot_id)
        last = db.get(SessionSlot, self.end_slot_id) if self.end_slot_id else None
        if not last or last.id == first.id:
            return first.label
        return f"{first.shift.title()} {first.number}+{last.number} · {first.start:%H:%M}-{last.end:%H:%M}"


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime)
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(40))
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[str] = mapped_column(Text, default="")


class Student(Base):
    __tablename__ = "students"
    id: Mapped[int] = mapped_column(primary_key=True)
    student_code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"))
    phone: Mapped[str | None] = mapped_column(String(30))
    telegram_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    invite_token: Mapped[str | None] = mapped_column(String(40), nullable=True)  # printed on the student's QR card
    lang: Mapped[str] = mapped_column(String(3), default="km")
    # registration / profile (v3.4) - filled by the student in Telegram or by admin on the web
    gender: Mapped[str | None] = mapped_column(String(10), nullable=True)
    dob: Mapped[date | None] = mapped_column(Date, nullable=True)
    email: Mapped[str | None] = mapped_column(String(120), nullable=True)
    address: Mapped[str | None] = mapped_column(String(250), nullable=True)
    parent_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    parent_phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    photo: Mapped[str | None] = mapped_column(String(80), nullable=True)
    registered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # profile completed in Telegram
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | dropped | graduated
    left_on: Mapped[date | None] = mapped_column(Date, nullable=True)  # day the student dropped out / graduated
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # confirmed own info in Telegram
    verify_asked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # sample student (services/seats.py): "" = normal, "open" = QR card free / being filled in, "sent" = admin must verify
    seat: Mapped[str] = mapped_column(String(8), default="")
    seat_no: Mapped[int | None] = mapped_column(Integer, nullable=True)  # number on the printed card
    seat_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # admin verified: see admin_locked
    klass: Mapped[ClassGroup] = relationship(foreign_keys=[class_id])

    @property
    def admin_locked(self) -> bool:
        """An admin verified this student: the student can no longer change or request anything, only admins can.
        (A used sample card without locked_at was verified in v3.6.0.)"""
        return not self.seat and bool(self.locked_at or self.seat_no)

    @property
    def free_card(self) -> bool:
        return bool(self.seat) and not self.telegram_id and self.name.startswith("Student ")


def is_free_card():
    """SQL condition: a sample card nobody uses. A card with a real name belongs to someone, even while its phone is
    unlinked (Reset QR after a lost phone)."""
    return (Student.seat != "") & Student.telegram_id.is_(None) & Student.name.like("Student %")


def is_real_student():
    """SQL condition: a person, not a sample card that nobody has scanned yet."""
    return ~is_free_card()


class User(Base):
    """Dashboard login (separate from Telegram teachers)."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(40), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(15), default="admin")  # admin|superadmin|head
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class StudentAttendance(Base):
    """One row per student per teaching session (linked to the teacher's check-in record)."""
    __tablename__ = "student_attendance"
    id: Mapped[int] = mapped_column(primary_key=True)
    ta_id: Mapped[int] = mapped_column(ForeignKey("teacher_attendance.id"), index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    day: Mapped[date] = mapped_column(Date, index=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"))
    status: Mapped[str] = mapped_column(String(12), default="present")  # present|absent|late|permission
    note: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(DateTime)
    updated_by: Mapped[str] = mapped_column(String(40), default="")
    method: Mapped[str] = mapped_column(String(10), default="teacher")  # teacher | self (QR/Telegram + location)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)
    distance_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (UniqueConstraint("ta_id", "student_id", name="uq_ta_student"),)


class SessionSurvey(Base):
    __tablename__ = "session_surveys"
    id: Mapped[int] = mapped_column(primary_key=True)
    ta_id: Mapped[int] = mapped_column(ForeignKey("teacher_attendance.id"), unique=True)
    issues: Mapped[str] = mapped_column(String(200), default="")  # csv: none,equipment,room,few_students,other
    remarks: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.id"), index=True)
    kind: Mapped[str] = mapped_column(String(15), default="personal")  # sick|personal|mission|other
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|approved|rejected|cancelled
    comment: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    substitute_id: Mapped[int | None] = mapped_column(ForeignKey("teachers.id"), nullable=True)


class ReminderLog(Base):
    """Prevents duplicate reminders (one per teacher/day/slot/kind)."""
    __tablename__ = "reminder_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[int] = mapped_column(Integer)
    day: Mapped[date] = mapped_column(Date)
    slot_id: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(15))
    __table_args__ = (UniqueConstraint("teacher_id", "day", "slot_id", "kind", name="uq_reminder"),)


class CalendarEvent(Base):
    """Academic calendar entered by admin. kind:
    semester = teaching term (if any semester exists, days outside every semester have no classes),
    holiday / break / exam = no regular classes, event = information only."""
    __tablename__ = "calendar_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150))
    kind: Mapped[str] = mapped_column(String(12), default="holiday")
    start: Mapped[date] = mapped_column(Date, index=True)
    end: Mapped[date] = mapped_column(Date)
    faculty_id: Mapped[int | None] = mapped_column(ForeignKey("faculties.id"), nullable=True)  # None = whole institute
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class InfoFix(Base):
    """A teacher/student said their stored information is wrong (from the Telegram verify message)."""
    __tablename__ = "info_fixes"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # teacher | student
    person_id: Mapped[int] = mapped_column(Integer, index=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    changes: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON {field: value}: apply on approval; None = free text
    reply: Mapped[str | None] = mapped_column(String(300), nullable=True)  # why it was rejected
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | done | rejected | replaced
    done_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Announcement(Base):
    """School news / event sent through the bot."""
    __tablename__ = "announcements"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(150))
    body: Mapped[str] = mapped_column(Text, default="")
    audience: Mapped[str] = mapped_column(String(30))  # all | teachers | students | faculty:<id> | class:<id> | heads
    event_day: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    created_by: Mapped[str] = mapped_column(String(40), default="")
    recipients: Mapped[int] = mapped_column(Integer, default=0)


class Outbox(Base):
    """Messages waiting for the bot process to send (so the web page never blocks on Telegram)."""
    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    text: Mapped[str] = mapped_column(Text)
    markup: Mapped[str | None] = mapped_column(Text, nullable=True)  # inline keyboard as JSON
    ref: Mapped[str] = mapped_column(String(30), default="", index=True)  # ann:<id> | verify | fix
    created_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(10), default="queued", index=True)  # queued | sent | failed
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)


# "Verified" means the person confirmed exactly this data, so changing any of it clears the mark - whoever changes it
# (dashboard, import, bot). Class / faculty moves are administrative and keep it.
VERIFIED_FIELDS = {
    Student: ("student_code", "name", "gender", "dob", "phone", "email", "address", "parent_name", "parent_phone"),
    Teacher: ("teacher_code", "name", "name_km", "gender", "dob", "phone", "email", "position", "degree", "specialty",
              "hire_date"),
}


@event.listens_for(Session, "before_flush")
def _clear_verified(session, _ctx, _instances):
    for o in list(session.dirty):
        fields = VERIFIED_FIELDS.get(type(o))
        if not fields or not o.verified_at or getattr(o, "admin_locked", False):  # admin verified: only admins edit it
            continue
        attrs = inspect(o).attrs
        if attrs.verified_at.history.has_changes():  # being confirmed right now
            continue
        for k in fields:
            h = attrs[k].history
            if not h.has_changes():
                continue
            if h.deleted:
                old = h.deleted[0]
            else:  # old value was not loaded
                with session.no_autoflush:
                    old = session.scalar(select(getattr(type(o), k)).where(type(o).id == o.id))
            if (old or None) != (h.added[0] or None):
                o.verified_at = None
                break
