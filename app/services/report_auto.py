"""Scheduled report to admins on Telegram (weekly = Mondays, monthly = 1st), called from the bot's 1-minute tick."""
from datetime import datetime

from sqlalchemy.orm import Session

from . import reports as rp, settings as cfgs, telegram_send as tgs

SEND_HOUR = 8


def due(db: Session, now: datetime):
    mode = cfgs.get_text(db, "report_auto", "off")
    if mode == "off" or now.hour < SEND_HOUR:
        return None
    today = now.date()
    if mode == "weekly" and today.weekday() == 0:
        key, rng = f"w{today.isocalendar().year}-{today.isocalendar().week}", "lastweek"
    elif mode == "monthly" and today.day == 1:
        key, rng = f"m{today:%Y-%m}", "lastmonth"
    else:
        return None
    if cfgs.get_text(db, "report_last_auto", "") == key:
        return None
    s, e = rp.quick_range(rng, today)
    return key, s, e


def build(db: Session, s, e) -> tuple[list[tuple[str, bytes]], str]:
    cfg = rp.ReportCfg.load(db)
    rows = rp.teacher_rows(db, s, e, cfg)
    summ = rp.sort_summary(rp.teacher_summary(rows, "total", cfg), "name")
    tot = rp.totals(summ, cfg)
    title, sub = "Teacher teaching-time report", f"{s} → {e}"
    st_rows = rp.student_rows(db, s, e)
    st_sum = rp.sort_student(rp.student_summary(st_rows, "class"), "name")
    files = [(f"teacher_report_{s}_{e}.pdf", rp.teacher_pdf(summ, tot, title, sub, cfg)),
             (f"teacher_report_{s}_{e}.xlsx", rp.teacher_xlsx(rows, summ, tot, title, sub, cfg)),
             (f"student_report_{s}_{e}.xlsx", rp.student_xlsx(st_rows, st_sum, "class", "Student attendance report", sub))]
    return files, f"Automatic report {s} → {e}\nTeaching time: {tot['hm']} h in {tot['sessions']} sessions"


def run(db: Session, now: datetime) -> str | None:
    d = due(db, now)
    if not d:
        return None
    key, s, e = d
    files, caption = build(db, s, e)
    res = tgs.send_to_admins(db, files, caption)
    if any(ok for _, ok, _ in res):
        cfgs.set_text(db, "report_last_auto", key)  # only mark done when at least one admin got it
    return f"{sum(1 for r in res if r[1])}/{len(res)} sent"
