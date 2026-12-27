"""Daily attendance summary for admins (Telegram text + Excel), sent once a day at report_daily_hour."""
import html
import io
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ClassGroup, SessionSlot, StudentAttendance, Subject, Teacher, TeacherAttendance, TimetableEntry
from . import leave, sessions as ss, settings as cfgs, telegram_send as tgs


def summary(db: Session, day: date, now: datetime | None = None) -> dict:
    now = now or ss.now_local()
    rules = cfgs.get_rules(db)
    T = {t.id: t for t in db.scalars(select(Teacher))}
    C = {c.id: c for c in db.scalars(select(ClassGroup))}
    S = {s.id: s for s in db.scalars(select(Subject))}
    slots = {s.id: s for s in db.scalars(select(SessionSlot))}
    recs = [r for r in db.scalars(select(TeacherAttendance).where(TeacherAttendance.day == day).order_by(TeacherAttendance.start_time))
            if "test" not in (r.flags or "").split(",")]  # test-mode records are not real teaching
    test_ta = {r.id for r in db.scalars(select(TeacherAttendance).where(TeacherAttendance.day == day))} - {r.id for r in recs}
    covered = {(r.teacher_id, sid) for r in recs for sid in ss.covered_slot_ids(db, r)}
    on_leave = leave.on_leave_ids(db, day)
    missed, scheduled = [], 0
    for e in db.scalars(select(TimetableEntry).where(TimetableEntry.weekday == day.weekday())):
        t = T.get(e.teacher_id)
        if not t or ss.is_holiday(db, day, t.faculty_id) or e.teacher_id in on_leave:
            continue
        scheduled += 1
        sl = slots[e.slot_id]
        st, en = ss.slot_bounds(sl, day)
        closed = st + timedelta(minutes=rules.max_late_min) if rules.max_late_min else en
        if (t.id, sl.id) not in covered and now >= closed:
            missed.append({"teacher": t, "slot": sl, "class": C.get(e.class_id), "subject": S.get(e.subject_id)})
    rows = [{"r": r, "t": T.get(r.teacher_id), "c": C.get(r.class_id), "s": S.get(r.subject_id)} for r in recs]
    late = [x for x in rows if x["r"].is_late]
    no_out = [x for x in rows if x["r"].missing_checkout or x["r"].status == "open"]
    # students per class
    cls_tot: dict[int, dict] = {}
    for m in db.scalars(select(StudentAttendance).where(StudentAttendance.day == day)):
        if m.ta_id in test_ta:
            continue
        d = cls_tot.setdefault(m.class_id, {"present": 0, "late": 0, "absent": 0, "permission": 0})
        d[m.status] = d.get(m.status, 0) + 1
    classes = []
    for cid, d in sorted(cls_tot.items(), key=lambda kv: (C[kv[0]].faculty_id, C[kv[0]].year, C[kv[0]].name) if kv[0] in C else (0, 0, "")):
        counted = d["present"] + d["late"] + d["absent"]
        classes.append({"class": C.get(cid), **d, "pct": round(100 * (d["present"] + d["late"]) / counted) if counted else None})
    return {"day": day, "scheduled": scheduled, "rows": rows, "late": late, "missed": missed, "no_out": no_out,
            "on_leave": [T[i] for i in on_leave if i in T], "classes": classes,
            "no_class": ss.no_class_reason(db, day)}


def text(s: dict) -> str:
    e = html.escape
    lines = [f"📊 <b>Daily attendance report · {s['day']:%a %d %b %Y}</b>"]
    if s["no_class"]:
        lines.append(f"🚫 No classes: {e(s['no_class'])}")
    on_time = len(s["rows"]) - len(s["late"])
    lines.append(f"Scheduled sessions: {s['scheduled']} · checked in: {len(s['rows'])} "
                 f"(✅ on time {on_time} · 🕒 late {len(s['late'])}) · ❌ missed {len(s['missed'])}")
    if s["late"]:
        lines.append("\n🕒 <b>Late</b>")
        lines += [f"• {e(x['t'].name if x['t'] else '?')} - {x['r'].late_minutes} min · {e(x['r'].slots_label)} · "
                  f"{e(x['c'].name if x['c'] else '')}" for x in s["late"][:25]]
    if s["missed"]:
        lines.append("\n❌ <b>Missed (no check-in)</b>")
        lines += [f"• {e(x['teacher'].name)} · {e(x['slot'].label)} · {e(x['class'].name if x['class'] else '')}"
                  for x in s["missed"][:25]]
    if s["on_leave"]:
        lines.append("\n🏖 <b>On leave</b>: " + ", ".join(e(t.name) for t in s["on_leave"][:30]))
    if s["no_out"]:
        lines.append(f"\n⏹ No check-out: {len(s['no_out'])}")
    if s["classes"]:
        lines.append("\n👥 <b>Students</b> (✅ present · 🕒 late · ❌ absent · 📝 permission)")
        for c in s["classes"][:30]:
            pct = f"{c['pct']}%" if c["pct"] is not None else "-"
            lines.append(f"• {e(c['class'].name if c['class'] else '?')}: ✅{c['present']} 🕒{c['late']} ❌{c['absent']} "
                         f"📝{c['permission']} · {pct}")
    return "\n".join(lines)[:4000]


def xlsx(s: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Teachers"
    ws.append(["Teacher ID", "Teacher", "Faculty", "Session", "Class", "Subject", "Check-in", "Check-out", "Late (min)", "Status"])
    for x in s["rows"]:
        r, t = x["r"], x["t"]
        ws.append([t.teacher_code if t else "", t.name if t else "", t.faculty.name_en if t else "", r.slots_label,
                   x["c"].name if x["c"] else "", x["s"].name if x["s"] else "", f"{r.start_time:%H:%M}",
                   f"{r.end_time:%H:%M}" if r.end_time else "", r.late_minutes if r.is_late else 0, r.status])
    ws2 = wb.create_sheet("Missed")
    ws2.append(["Teacher ID", "Teacher", "Session", "Class", "Subject"])
    for x in s["missed"]:
        ws2.append([x["teacher"].teacher_code, x["teacher"].name, x["slot"].label, x["class"].name if x["class"] else "",
                    x["subject"].name if x["subject"] else ""])
    ws3 = wb.create_sheet("Students")
    ws3.append(["Class", "Present", "Late", "Absent", "Permission", "Attendance %"])
    for c in s["classes"]:
        ws3.append([c["class"].name if c["class"] else "", c["present"], c["late"], c["absent"], c["permission"], c["pct"]])
    for w in (ws, ws2, ws3):
        for cell in w[1]:
            cell.font = Font(bold=True)
        for col in w.columns:
            w.column_dimensions[col[0].column_letter].width = 18
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def send(db: Session, day: date, now: datetime | None = None) -> list[tuple[str, bool, str]]:
    s = summary(db, day, now)
    admins = tgs.admin_chat_ids(db)
    if not admins:
        return [("(no admin)", False, "No approved admin has linked Telegram yet.")]
    out = []
    data = xlsx(s)
    for name, cid in admins:
        ok, msg = tgs.send_message(cid, text(s), html=True)
        if ok:
            ok, msg = tgs.send_document(cid, data, f"daily_report_{day}.xlsx")
        out.append((name, ok, msg))
    return out


def due(db: Session, now: datetime) -> date | None:
    rules = cfgs.get_rules(db)
    if not rules.report_daily or now.hour < rules.report_daily_hour:
        return None
    if cfgs.get_text(db, "report_last_daily", "") == now.date().isoformat():
        return None
    return now.date()


def run(db: Session, now: datetime) -> str | None:
    day = due(db, now)
    if not day:
        return None
    res = send(db, day, now)
    if any(ok for _, ok, _ in res) or res[0][0] == "(no admin)":  # network error -> retried next minute
        cfgs.set_text(db, "report_last_daily", day.isoformat())
    return f"{sum(1 for r in res if r[1])}/{len(res)} sent"
