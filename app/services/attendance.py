"""Teacher check-in / check-out business logic (independent of Telegram)."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..config import config
from ..models import Campus, SessionSlot, Teacher, TeacherAttendance, AuditLog
from . import geo, sessions as ss, settings as cfgs


@dataclass
class Result:
    ok: bool
    code: str  # machine code, used by bot for translated message
    record: TeacherAttendance | None = None
    distance_m: float | None = None
    radius_m: float | None = None
    flags: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)


def _validate_location(lat, lng, acc, sent_at, forwarded, now, rules) -> tuple[str | None, list[str]]:
    """Return (reject_code, flags)."""
    flags: list[str] = []
    if forwarded:
        return "forwarded_location", flags
    if sent_at is not None and (now - sent_at) > timedelta(seconds=rules.location_max_age_sec):
        return "old_location", flags
    if acc is not None and acc > rules.min_accuracy_m:
        flags.append("low_accuracy")
    return None, flags


def _audit(db, actor, action, rec):
    db.add(AuditLog(at=ss.now_local(), actor=actor, action=action, entity="teacher_attendance",
                    entity_id=rec.id, detail=f"teacher={rec.teacher_id} slot={rec.slot_id}"))


def check_in(db: Session, teacher: Teacher, *, class_id: int, subject_id: int, slot_id: int,
             lat: float, lng: float, accuracy: float | None = None,
             sent_at: datetime | None = None, forwarded: bool = False,
             now: datetime | None = None) -> Result:
    now = now or ss.now_local()
    if teacher.status != "approved":
        return Result(False, "not_approved")
    rules = cfgs.get_rules(db)
    reject, flags = _validate_location(lat, lng, accuracy, sent_at, forwarded, now, rules)
    if reject:
        return Result(False, reject)
    if ss.is_holiday(db, now.date()):
        return Result(False, "holiday")
    slot = db.get(SessionSlot, slot_id)
    if slot is None:
        return Result(False, "bad_slot")

    campuses = list(db.scalars(select(Campus)))
    g = geo.check_geofence(lat, lng, campuses)
    if not g.inside:  # REJECT: no record created
        return Result(False, "outside", distance_m=g.distance_m, radius_m=g.radius_m)

    open_rec = db.scalar(select(TeacherAttendance).where(
        TeacherAttendance.teacher_id == teacher.id, TeacherAttendance.status == "open"))
    if open_rec:
        return Result(False, "already_open", record=open_rec)
    dup = db.scalar(select(TeacherAttendance).where(
        TeacherAttendance.teacher_id == teacher.id, TeacherAttendance.day == now.date(),
        TeacherAttendance.slot_id == slot_id))
    if dup:
        return Result(False, "duplicate", record=dup)

    # suspicious pattern: exactly identical coordinates as the previous check-in
    prev = db.scalar(select(TeacherAttendance).where(TeacherAttendance.teacher_id == teacher.id)
                     .order_by(TeacherAttendance.id.desc()).limit(1))
    if prev and prev.in_lat == lat and prev.in_lng == lng:
        flags.append("same_coords")

    st, _ = ss.slot_bounds(slot, now.date())
    late, late_min = ss.calc_late(st, now, rules.late_after_min)
    rec = TeacherAttendance(
        teacher_id=teacher.id, day=now.date(), slot_id=slot_id, class_id=class_id, subject_id=subject_id,
        start_time=now, status="open", is_late=late, late_minutes=late_min if late else 0,
        in_lat=lat, in_lng=lng, in_distance_m=g.distance_m, in_accuracy_m=accuracy,
        flags=",".join(flags))
    db.add(rec)
    db.flush()
    _audit(db, f"teacher:{teacher.teacher_code}", "check_in", rec)
    db.commit()
    return Result(True, "checked_in", record=rec, distance_m=g.distance_m, flags=flags)


def check_out(db: Session, teacher: Teacher, *, lat: float, lng: float, accuracy: float | None = None,
              sent_at: datetime | None = None, forwarded: bool = False,
              now: datetime | None = None) -> Result:
    now = now or ss.now_local()
    rules = cfgs.get_rules(db)
    reject, flags = _validate_location(lat, lng, accuracy, sent_at, forwarded, now, rules)
    if reject:
        return Result(False, reject)
    rec = db.scalar(select(TeacherAttendance).where(
        TeacherAttendance.teacher_id == teacher.id, TeacherAttendance.status == "open"))
    if rec is None:
        return Result(False, "no_open")
    g = geo.check_geofence(lat, lng, list(db.scalars(select(Campus))))
    if not g.inside:
        return Result(False, "outside", distance_m=g.distance_m, radius_m=g.radius_m)
    slot = db.get(SessionSlot, rec.slot_id)
    _, en = ss.slot_bounds(slot, rec.day)
    rec.end_time, rec.status = now, "closed"
    rec.duration_min = ss.calc_duration_min(rec.start_time, now)
    rec.early_end = ss.calc_early_end(en, now, rules.early_end_min)
    rec.out_lat, rec.out_lng, rec.out_distance_m = lat, lng, g.distance_m
    if flags:
        rec.flags = ",".join(filter(None, [rec.flags, *flags]))
    _audit(db, f"teacher:{teacher.teacher_code}", "check_out", rec)
    db.commit()
    return Result(True, "checked_out", record=rec, distance_m=g.distance_m)


def auto_close_open(db: Session, now: datetime | None = None) -> int:
    """Close sessions whose slot has ended without check-out; flag missing_checkout. Run by scheduler."""
    now = now or ss.now_local()
    grace = timedelta(minutes=cfgs.get_rules(db).autoclose_grace_min)
    n = 0
    for rec in db.scalars(select(TeacherAttendance).where(TeacherAttendance.status == "open")):
        slot = db.get(SessionSlot, rec.slot_id)
        _, en = ss.slot_bounds(slot, rec.day)
        if now >= en + grace:
            rec.end_time, rec.status, rec.missing_checkout = en, "auto_closed", True  # counted until slot end
            rec.duration_min = ss.calc_duration_min(rec.start_time, en)
            _audit(db, "system", "auto_close", rec)
            n += 1
    db.commit()
    return n
