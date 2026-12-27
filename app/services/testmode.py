"""Test mode: lets every teacher try check-in at any time while the system is being set up.

While active (until test_until, set by an admin):
  * teachers can start any session at any time: no 30-min block, no holiday / outside-semester block,
    no timetable needed (Telegram: Start Teaching -> session -> class -> subject), and can repeat the same session;
  * optional "anywhere": the campus circle is not enforced (for trying it away from campus);
  * every record made is flagged "test": shown with 🧪, excluded from all reports and the daily report,
    and removable with one click (Settings -> Test mode);
  * late / missed reminders and head/admin alerts are paused.
It switches itself off at test_until."""
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import TeacherAttendance
from . import sessions as ss, settings as cfgs

FLAG = "test"
MAX_HOURS = 72


def until(db: Session) -> datetime | None:
    try:
        return datetime.fromisoformat(cfgs.get_text(db, "test_until", ""))
    except ValueError:
        return None


def active(db: Session, now: datetime | None = None) -> bool:
    u = until(db)
    return bool(u) and (now or ss.now_local()) < u


def anywhere(db: Session, now: datetime | None = None) -> bool:
    return active(db, now) and cfgs.get_text(db, "test_anywhere", "0") == "1"


def enable(db: Session, hours: float, anywhere_: bool, now: datetime | None = None) -> datetime:
    u = (now or ss.now_local()) + timedelta(hours=max(0.25, min(float(hours), MAX_HOURS)))
    cfgs.set_text(db, "test_until", u.isoformat(timespec="minutes"))
    cfgs.set_text(db, "test_anywhere", "1" if anywhere_ else "0")
    return u


def disable(db: Session) -> None:
    cfgs.set_text(db, "test_until", "")


def is_test(rec: TeacherAttendance) -> bool:
    return FLAG in (rec.flags or "").split(",")


def test_ids(db: Session) -> list[int]:
    return [r.id for r in db.scalars(select(TeacherAttendance).where(TeacherAttendance.flags.like(f"%{FLAG}%"))) if is_test(r)]


def purge(db: Session) -> int:
    """Delete every test record (with its student marks and survey)."""
    from .purge import _drop_sessions
    ids = test_ids(db)
    _drop_sessions(db, ids)
    db.commit()
    return len(ids)


def info(db: Session) -> dict:
    u = until(db)
    on = active(db)
    return {"on": on, "until": u if on else None, "anywhere": on and cfgs.get_text(db, "test_anywhere", "0") == "1",
            "records": len(test_ids(db))}
