"""Teacher check-in / check-out business logic (independent of Telegram)."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..config import config
from ..models import Campus, SessionSlot, Teacher, TeacherAttendance, AuditLog
from . import geo, sessions as ss, settings as cfgs, testmode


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
    test = testmode.active(db, now)  # admin is testing: any time, any day, repeatable
    if test:
        flags.append(testmode.FLAG)
    if not test and ss.is_holiday(db, now.date(), teacher.faculty_id):
        return Result(False, "holiday")
    slot = db.get(SessionSlot, slot_id)
    if slot is None:
        return Result(False, "bad_slot")
    taken = ss.records_by_slot(db, teacher.id, now.date())
    if test:  # a finished TEST record may be repeated: drop it
        old = [r for r in {id(r): r for r in taken.values()}.values() if testmode.is_test(r) and r.status != "open"]
        if old:
            from .purge import _drop_sessions
            _drop_sessions(db, [r.id for r in old])
            db.commit()
            taken = ss.records_by_slot(db, teacher.id, now.date())
    if slot.id in taken:  # this session (or the double period containing it) is already recorded
        return Result(False, "already_open" if taken[slot.id].status == "open" else "duplicate", record=taken[slot.id])

    # too early: the check-in window is not open yet (stops starting an afternoon class in the morning by mistake)
    opens = None if test else ss.early_until(slot, now, rules.early_in_min)
    if opens:
        return Result(False, "too_early", extra={"opens": opens, "start": slot.start})

    # double period: one scan covers the following sessions of the same class + subject
    blk = ss.block_slots(db, teacher.id, class_id, subject_id, now.date(), slot) if rules.double_period else [slot]
    # too late: a session cannot be started more than max_late_min after its start; in a double period the
    # teacher can still start the next part
    skipped = []
    while not test and rules.max_late_min and blk and now > ss.slot_bounds(blk[0], now.date())[0] + timedelta(minutes=rules.max_late_min):
        skipped.append(blk.pop(0))
    if not blk:
        late = int((now - ss.slot_bounds(skipped[0], now.date())[0]).total_seconds() // 60)
        return Result(False, "too_late", extra={"late_min": late, "max": rules.max_late_min, "skipped": skipped})

    campuses = list(db.scalars(select(Campus)))
    g = geo.check_geofence(lat, lng, campuses)
    if not g.inside and testmode.anywhere(db, now):
        flags.append("outside_test")
    elif not g.inside:  # REJECT: no record created
        return Result(False, "outside", distance_m=g.distance_m, radius_m=g.radius_m)

    open_rec = db.scalar(select(TeacherAttendance).where(
        TeacherAttendance.teacher_id == teacher.id, TeacherAttendance.status == "open"))
    if open_rec:
        return Result(False, "already_open", record=open_rec)
    if blk[0].id in taken:
        return Result(False, "duplicate", record=taken[blk[0].id])
    blk = blk[:next((i for i, s in enumerate(blk) if s.id in taken), len(blk))]  # stop before an already-recorded slot

    # suspicious pattern: exactly identical coordinates as the previous check-in
    prev = db.scalar(select(TeacherAttendance).where(TeacherAttendance.teacher_id == teacher.id)
                     .order_by(TeacherAttendance.id.desc()).limit(1))
    if prev and prev.in_lat == lat and prev.in_lng == lng:
        flags.append("same_coords")

    first = blk[0]
    st, _ = ss.slot_bounds(first, now.date())
    late, late_min = ss.calc_late(st, now, rules.late_after_min)
    rec = TeacherAttendance(
        teacher_id=teacher.id, day=now.date(), slot_id=first.id, class_id=class_id, subject_id=subject_id,
        end_slot_id=blk[-1].id if len(blk) > 1 else None,
        start_time=now, status="open", is_late=late, late_minutes=late_min if late else 0,
        in_lat=lat, in_lng=lng, in_distance_m=g.distance_m, in_accuracy_m=accuracy,
        flags=",".join(flags))
    db.add(rec)
    db.flush()
    _audit(db, f"teacher:{teacher.teacher_code}", "check_in", rec)
    db.commit()
    return Result(True, "checked_in", record=rec, distance_m=g.distance_m, flags=flags,
                  extra={"slots": blk, "skipped": skipped, "max": rules.max_late_min})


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
    if not g.inside and not (testmode.is_test(rec) and testmode.anywhere(db, now)):
        return Result(False, "outside", distance_m=g.distance_m, radius_m=g.radius_m)
    _, en = ss.record_bounds(db, rec)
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
        _, en = ss.record_bounds(db, rec)
        if now >= en + grace:
            rec.end_time, rec.status, rec.missing_checkout = en, "auto_closed", True  # counted until slot end
            rec.duration_min = ss.calc_duration_min(rec.start_time, en)
            _audit(db, "system", "auto_close", rec)
            n += 1
    db.commit()
    return n
