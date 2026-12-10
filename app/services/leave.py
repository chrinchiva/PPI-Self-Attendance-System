"""Teacher leave / permission requests."""
from datetime import date, datetime, timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..models import LeaveRequest, Teacher
from . import sessions as ss

KINDS = ["sick", "personal", "mission", "other"]


def create(db: Session, teacher: Teacher, kind: str, date_from: date, days: int = 1, reason: str | None = None,
           now: datetime | None = None) -> LeaveRequest:
    if kind not in KINDS:
        kind = "other"
    days = max(1, min(int(days), 60))
    overlap = db.scalar(select(LeaveRequest).where(
        LeaveRequest.teacher_id == teacher.id, LeaveRequest.status.in_(["pending", "approved"]),
        LeaveRequest.date_from <= date_from + timedelta(days=days - 1), LeaveRequest.date_to >= date_from))
    if overlap:
        raise ValueError("overlap")
    lr = LeaveRequest(teacher_id=teacher.id, kind=kind, date_from=date_from, date_to=date_from + timedelta(days=days - 1),
                      reason=reason, status="pending", created_at=now or ss.now_local())
    db.add(lr)
    db.commit()
    return lr


def decide(db: Session, lr: LeaveRequest, approve: bool, by: str, comment: str | None = None, now=None) -> LeaveRequest:
    if lr.status != "pending":
        raise ValueError("already_decided")
    lr.status = "approved" if approve else "rejected"
    lr.decided_by, lr.comment, lr.decided_at = by, comment, now or ss.now_local()
    db.commit()
    return lr


def cancel(db: Session, lr: LeaveRequest) -> None:
    if lr.status == "pending":
        lr.status = "cancelled"
        db.commit()


def on_leave_ids(db: Session, day: date) -> set[int]:
    """Teacher ids with an APPROVED leave covering `day`."""
    return {r.teacher_id for r in db.scalars(select(LeaveRequest).where(
        LeaveRequest.status == "approved", LeaveRequest.date_from <= day, LeaveRequest.date_to >= day))}
