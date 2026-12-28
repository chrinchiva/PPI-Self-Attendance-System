"""Teacher teaching-time report and student attendance reports (+ Excel / PDF export).

Teaching time per session ("basis", setting report_basis):
  capped    (default) only the overlap between the teacher's check-in..check-out and the scheduled slot is counted:
            late arrival is deducted, staying longer is not paid, early check-in is ignored.
  actual    check-in .. check-out exactly as recorded.
  scheduled the full slot length for every session the teacher attended (late or not).
A session shorter than report_min_minutes counts 0. Open sessions (no check-out yet) count 0 and are flagged.
"""
from __future__ import annotations

import io
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import paths
from ..models import (ClassGroup, Faculty, SessionSlot, Student, StudentAttendance, Subject, Teacher, TeacherAttendance)
from . import settings as cfgs

BASES = {"capped": "Scheduled window only (late deducted, overtime not counted)",
         "actual": "Actual check-in to check-out",
         "scheduled": "Full scheduled session length"}
GROUPS = {"total": "Total", "day": "Per day", "week": "Per week", "month": "Per month"}


@dataclass
class ReportCfg:
    basis: str = "capped"
    min_minutes: int = 0
    period_min: int = 90

    @classmethod
    def load(cls, db: Session) -> "ReportCfg":
        def num(k, d):
            try:
                return int(cfgs.get_text(db, k, str(d)))
            except ValueError:
                return d
        b = cfgs.get_text(db, "report_basis", "capped")
        return cls(b if b in BASES else "capped", max(0, num("report_min_minutes", 0)), max(1, num("report_period_min", 90)))


def save_cfg(db: Session, basis: str, min_minutes: int, period_min: int) -> None:
    cfgs.set_text(db, "report_basis", basis if basis in BASES else "capped")
    cfgs.set_text(db, "report_min_minutes", str(max(0, min_minutes)))
    cfgs.set_text(db, "report_period_min", str(max(1, period_min)))


# ----------------------------------------------------------------- date helpers
def quick_range(name: str, today: date) -> tuple[date | None, date | None]:
    if name == "today":
        return today, today
    if name == "week":
        s = today - timedelta(days=today.weekday())
        return s, s + timedelta(days=6)
    if name == "lastweek":
        s = today - timedelta(days=today.weekday() + 7)
        return s, s + timedelta(days=6)
    if name == "month":
        s = today.replace(day=1)
        return s, (s.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    if name == "lastmonth":
        e = today.replace(day=1) - timedelta(days=1)
        return e.replace(day=1), e
    if name == "all":
        return None, None
    return None, None


def parse_date(v: str | None) -> date | None:
    try:
        return date.fromisoformat(v) if v else None
    except ValueError:
        return None


def bucket(d: date, group: str) -> str:
    if group == "day":
        return d.isoformat()
    if group == "week":
        s = d - timedelta(days=d.weekday())
        return f"{s.isoformat()} → {(s + timedelta(days=6)).isoformat()}"
    if group == "month":
        return d.strftime("%Y-%m")
    return "Total"


def class_label(c: ClassGroup | None) -> str:
    if not c:
        return ""
    return f"{c.faculty.name_en} · Y{c.year} · {c.name}" + (f" ({c.term})" if c.term and not c.active else "")


# ----------------------------------------------------------------- teacher report
def counted_minutes(r: TeacherAttendance, slot: SessionSlot, cfg: ReportCfg, last: SessionSlot | None = None) -> int:
    """last = final slot of a double period (scheduled window runs from slot.start to last.end)."""
    if r.end_time is None:
        return 0
    s_start = datetime.combine(r.day, slot.start)
    s_end = datetime.combine(r.day, (last or slot).end)
    sched = max(0, int((s_end - s_start).total_seconds() // 60))
    if cfg.basis == "scheduled":
        m = sched
    elif cfg.basis == "actual":
        m = max(0, int((r.end_time - r.start_time).total_seconds() // 60))
    else:
        a, b = max(r.start_time, s_start), min(r.end_time, s_end)
        m = max(0, int((b - a).total_seconds() // 60))
    return 0 if m < cfg.min_minutes else m


def teacher_rows(db: Session, start: date | None, end: date | None, cfg: ReportCfg, teacher_id: int = 0,
                 faculty_id: int = 0, class_id: int = 0, subject_id: int = 0) -> list[dict]:
    q = select(TeacherAttendance).order_by(TeacherAttendance.day, TeacherAttendance.start_time)
    if start:
        q = q.where(TeacherAttendance.day >= start)
    if end:
        q = q.where(TeacherAttendance.day <= end)
    if teacher_id:
        q = q.where(TeacherAttendance.teacher_id == teacher_id)
    if class_id:
        q = q.where(TeacherAttendance.class_id == class_id)
    if subject_id:
        q = q.where(TeacherAttendance.subject_id == subject_id)
    T = {t.id: t for t in db.scalars(select(Teacher))}
    C = {c.id: c for c in db.scalars(select(ClassGroup))}
    S = {s.id: s for s in db.scalars(select(Subject))}
    L = {s.id: s for s in db.scalars(select(SessionSlot))}
    rows = []
    for r in db.scalars(q):
        t = T.get(r.teacher_id)
        if not t or (faculty_id and t.faculty_id != faculty_id) or "test" in (r.flags or "").split(","):
            continue  # test-mode records never count
        m = counted_minutes(r, L[r.slot_id], cfg, L.get(r.end_slot_id))
        rows.append({"day": r.day, "teacher_id": t.id, "teacher": t.name, "code": t.teacher_code, "faculty": t.faculty.name_en,
                     "class": class_label(C.get(r.class_id)), "subject": S[r.subject_id].name if r.subject_id in S else "",
                     "slot": r.slots_label, "start": r.start_time, "end": r.end_time, "status": r.status,
                     "late_min": r.late_minutes if r.is_late else 0, "minutes": m,
                     "flag": "no check-out" if r.end_time is None else ("auto-closed" if r.status == "auto_closed" else "")})
    return rows


def hm(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


def teacher_summary(rows: list[dict], group: str, cfg: ReportCfg) -> list[dict]:
    """One line per (teacher, bucket): sessions, minutes, hours, periods."""
    acc: "OrderedDict[tuple, dict]" = OrderedDict()
    for r in rows:
        k = (r["teacher"], bucket(r["day"], group))
        a = acc.setdefault(k, {"teacher": r["teacher"], "code": r["code"], "faculty": r["faculty"], "bucket": k[1],
                               "sessions": 0, "minutes": 0, "late": 0, "late_min": 0, "open": 0})
        a["sessions"] += 1
        a["minutes"] += r["minutes"]
        a["late"] += 1 if r["late_min"] else 0
        a["late_min"] += r["late_min"]
        a["open"] += 1 if r["end"] is None else 0
    out = list(acc.values())
    for a in out:
        a["hours"] = round(a["minutes"] / 60, 2)
        a["hm"] = hm(a["minutes"])
        a["periods"] = round(a["minutes"] / cfg.period_min, 2)
    return out


def sort_summary(rows: list[dict], key: str) -> list[dict]:
    if key == "hours":
        return sorted(rows, key=lambda r: (-r["minutes"], r["teacher"]))
    if key == "sessions":
        return sorted(rows, key=lambda r: (-r["sessions"], r["teacher"]))
    if key == "late":
        return sorted(rows, key=lambda r: (-r["late_min"], r["teacher"]))
    return sorted(rows, key=lambda r: (r["teacher"].lower(), r["bucket"]))  # name


def totals(summary: list[dict], cfg: ReportCfg) -> dict:
    m = sum(a["minutes"] for a in summary)
    return {"sessions": sum(a["sessions"] for a in summary), "minutes": m, "hours": round(m / 60, 2), "hm": hm(m),
            "periods": round(m / cfg.period_min, 2), "late": sum(a["late"] for a in summary),
            "open": sum(a["open"] for a in summary)}


# ----------------------------------------------------------------- student report
def student_rows(db: Session, start: date | None, end: date | None, class_id: int = 0, faculty_id: int = 0, year: int = 0,
                 subject_id: int = 0, teacher_id: int = 0, student_id: int = 0) -> list[dict]:
    q = select(StudentAttendance, TeacherAttendance).join(TeacherAttendance, StudentAttendance.ta_id == TeacherAttendance.id)
    if start:
        q = q.where(StudentAttendance.day >= start)
    if end:
        q = q.where(StudentAttendance.day <= end)
    if class_id:
        q = q.where(StudentAttendance.class_id == class_id)
    if subject_id:
        q = q.where(TeacherAttendance.subject_id == subject_id)
    if teacher_id:
        q = q.where(TeacherAttendance.teacher_id == teacher_id)
    if student_id:
        q = q.where(StudentAttendance.student_id == student_id)
    q = q.order_by(StudentAttendance.day, TeacherAttendance.start_time)
    ST = {s.id: s for s in db.scalars(select(Student))}
    C = {c.id: c for c in db.scalars(select(ClassGroup))}
    S = {s.id: s for s in db.scalars(select(Subject))}
    T = {t.id: t for t in db.scalars(select(Teacher))}
    L = {s.id: s for s in db.scalars(select(SessionSlot))}
    rows = []
    for m, ta in db.execute(q):
        c = C.get(m.class_id)
        if not c or (faculty_id and c.faculty_id != faculty_id) or (year and c.year != year) \
                or "test" in (ta.flags or "").split(","):
            continue
        st = ST.get(m.student_id)
        if not st:
            continue
        rows.append({"day": m.day, "student_id": st.id, "code": st.student_code, "student": st.name, "class": class_label(c),
                     "subject": S[ta.subject_id].name if ta.subject_id in S else "",
                     "teacher": T[ta.teacher_id].name if ta.teacher_id in T else "", "slot": ta.slots_label,
                     "status": m.status, "how": "self 📍" if m.method == "self" else "teacher", "note": m.note or ""})
    return rows


STATUSES = ("present", "late", "absent", "permission")
STU_BY = {"student": "Per student", "subject": "Per lecture (subject)", "teacher": "Per teacher", "month": "Per month",
          "class": "Per class"}


def student_summary(rows: list[dict], by: str) -> list[dict]:
    """Counts per group. Attendance % = (present+late) / (sessions - permission)."""
    acc: "OrderedDict[tuple, dict]" = OrderedDict()
    for r in rows:
        if by == "student":
            k, label, extra = (r["student_id"],), r["student"], {"code": r["code"], "class": r["class"]}
        elif by == "subject":
            k, label, extra = (r["subject"], r["class"]), r["subject"], {"code": "", "class": r["class"]}
        elif by == "teacher":
            k, label, extra = (r["teacher"],), r["teacher"], {"code": "", "class": ""}
        elif by == "class":
            k, label, extra = (r["class"],), r["class"], {"code": "", "class": ""}
        else:
            k, label, extra = (r["day"].strftime("%Y-%m"),), r["day"].strftime("%Y-%m"), {"code": "", "class": ""}
        a = acc.setdefault(k, {"label": label, **extra, **{s: 0 for s in STATUSES}, "total": 0})
        a[r["status"]] = a.get(r["status"], 0) + 1
        a["total"] += 1
    out = list(acc.values())
    for a in out:
        denom = a["total"] - a["permission"]
        a["pct"] = round(100 * (a["present"] + a["late"]) / denom, 1) if denom > 0 else None
    return out


def sort_student(rows: list[dict], key: str) -> list[dict]:
    if key == "pct":
        return sorted(rows, key=lambda r: (r["pct"] is None, r["pct"] if r["pct"] is not None else 0, r["label"]))
    if key == "absent":
        return sorted(rows, key=lambda r: (-r["absent"], r["label"]))
    return sorted(rows, key=lambda r: ((r.get("class") or ""), r["label"].lower()))


# ----------------------------------------------------------------- Excel
def _xlsx(sheets: list[tuple[str, list[str], list[list]]], title: str, subtitle: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    wb.remove(wb.active)
    for name, head, data in sheets:
        ws = wb.create_sheet(name[:31])
        ws.append([title])
        ws.append([subtitle])
        ws.append([])
        ws.append(head)
        ws["A1"].font = Font(bold=True, size=14)
        for c in ws[4]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="2563EB")
            c.alignment = Alignment(horizontal="center")
        for row in data:
            ws.append(row)
        for i, h in enumerate(head, 1):
            width = max([len(str(h))] + [len(str(r[i - 1])) for r in data[:300] if i - 1 < len(r)]) + 2
            ws.column_dimensions[ws.cell(4, i).column_letter].width = min(max(width, 8), 40)
        ws.freeze_panes = "A5"
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def teacher_xlsx(rows, summary, tot, title, subtitle, cfg: ReportCfg) -> bytes:
    s_head = ["Teacher", "ID", "Faculty", "Period", "Sessions", "Minutes", "Hours (h:mm)", "Hours (decimal)",
              f"Periods (×{cfg.period_min} min)", "Late sessions", "Late minutes", "No check-out"]
    s_data = [[a["teacher"], a["code"], a["faculty"], a["bucket"], a["sessions"], a["minutes"], a["hm"], a["hours"], a["periods"],
               a["late"], a["late_min"], a["open"]] for a in summary]
    s_data.append(["TOTAL", "", "", "", tot["sessions"], tot["minutes"], tot["hm"], tot["hours"], tot["periods"], tot["late"], "", tot["open"]])
    d_head = ["Date", "Teacher", "Faculty", "Class", "Subject", "Session", "Check-in", "Check-out", "Late (min)", "Counted (min)", "Note"]
    d_data = [[r["day"], r["teacher"], r["faculty"], r["class"], r["subject"], r["slot"], r["start"].strftime("%H:%M"),
               r["end"].strftime("%H:%M") if r["end"] else "", r["late_min"], r["minutes"], r["flag"]] for r in rows]
    return _xlsx([("Summary", s_head, s_data), ("Details", d_head, d_data)], title, subtitle)


def student_xlsx(rows, summary, by, title, subtitle) -> bytes:
    s_head = [STU_BY[by].replace("Per ", "").title(), "ID", "Class", "Sessions", "Present", "Late", "Absent", "Permission", "Attendance %"]
    s_data = [[a["label"], a["code"], a["class"], a["total"], a["present"], a["late"], a["absent"], a["permission"],
               a["pct"] if a["pct"] is not None else ""] for a in summary]
    d_head = ["Date", "ID", "Student", "Class", "Subject", "Teacher", "Session", "Status", "How", "Note"]
    d_data = [[r["day"], r["code"], r["student"], r["class"], r["subject"], r["teacher"], r["slot"], r["status"], r["how"], r["note"]] for r in rows]
    return _xlsx([("Summary", s_head, s_data), ("Details", d_head, d_data)], title, subtitle)


# ----------------------------------------------------------------- PDF (Khmer + Latin via text shaping)
def _pdf(title: str, subtitle: str, head: list[str], data: list[list], widths: list[float], foot: str = "",
         total_row: list | None = None, brand: str = "PPI Attendance") -> bytes:
    from fpdf import FPDF
    fd = paths.resource("app", "web", "static", "fonts", "pdf")
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(True, margin=14)
    # Noto Sans Khmer also contains Latin letters/digits, so ONE font handles mixed Khmer+English text with correct shaping
    pdf.add_font("Khmer", "", str(fd / "NotoKhmer-Regular.ttf"))
    pdf.add_font("Khmer", "B", str(fd / "NotoKhmer-Bold.ttf"))
    try:
        pdf.set_text_shaping(True)  # needs uharfbuzz: correct Khmer vowel/sub-consonant shaping
    except Exception:
        pass
    pdf.add_page()
    logo = paths.resource("app", "web", "static", "logo.png")
    try:
        pdf.image(str(logo), x=10, y=8, w=12)
    except Exception:
        pass
    pdf.set_xy(25, 8)
    pdf.set_font("Khmer", "B", 15)
    pdf.cell(0, 7, title, new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(25)
    pdf.set_font("Khmer", "", 9)
    pdf.set_text_color(90, 100, 120)
    pdf.cell(0, 5, subtitle, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)
    total_w = pdf.w - pdf.l_margin - pdf.r_margin
    s = total_w / sum(widths)
    widths = [w * s for w in widths]

    def header():
        pdf.set_font("Khmer", "B", 8.5)
        pdf.set_fill_color(37, 99, 235)
        pdf.set_text_color(255, 255, 255)
        for h, w in zip(head, widths):
            pdf.cell(w, 7, h, border=0, align="C", fill=True)
        pdf.ln()
        pdf.set_text_color(20, 25, 40)

    header()
    pdf.set_font("Khmer", "", 8.5)
    for i, row in enumerate(data):
        if pdf.get_y() > pdf.h - 22:
            pdf.add_page()
            header()
            pdf.set_font("Khmer", "", 8.5)
        pdf.set_fill_color(244, 247, 252) if i % 2 else pdf.set_fill_color(255, 255, 255)
        for v, w in zip(row, widths):
            txt = "" if v is None else str(v)
            pdf.cell(w, 6.5, txt, border=0, fill=True, align="L" if not txt.replace(".", "").replace(":", "").replace("%", "").isdigit() else "R")
        pdf.ln()
    if total_row:
        pdf.set_font("Khmer", "B", 8.5)
        pdf.set_fill_color(226, 232, 245)
        for v, w in zip(total_row, widths):
            pdf.cell(w, 7, "" if v is None else str(v), fill=True, align="R" if str(v).replace(".", "").replace(":", "").isdigit() else "L")
        pdf.ln()
    pdf.set_auto_page_break(False)
    pdf.set_y(-12)
    pdf.set_font("Khmer", "", 7.5)
    pdf.set_text_color(120, 130, 150)
    pdf.cell(0, 5, f"{brand} · {foot} · generated {datetime.now():%Y-%m-%d %H:%M}", align="L")
    return bytes(pdf.output())


def teacher_pdf(summary, tot, title, subtitle, cfg: ReportCfg) -> bytes:
    head = ["Teacher", "ID", "Faculty", "Period", "Sessions", "Hours", "h:mm", f"Periods", "Late", "No out"]
    data = [[a["teacher"], a["code"], a["faculty"], a["bucket"], a["sessions"], a["hours"], a["hm"], a["periods"], a["late"], a["open"]] for a in summary]
    total = ["TOTAL", "", "", "", tot["sessions"], tot["hours"], tot["hm"], tot["periods"], tot["late"], tot["open"]]
    return _pdf(title, subtitle, head, data, [34, 14, 26, 36, 14, 14, 14, 14, 11, 12], f"basis: {cfg.basis}; 1 period = {cfg.period_min} min", total)


def student_pdf(summary, by, title, subtitle) -> bytes:
    head = [STU_BY[by].replace("Per ", "").title(), "ID", "Class", "Sessions", "Present", "Late", "Absent", "Permission", "Attend %"]
    data = [[a["label"], a["code"], a["class"], a["total"], a["present"], a["late"], a["absent"], a["permission"],
             "" if a["pct"] is None else f'{a["pct"]}%'] for a in summary]
    return _pdf(title, subtitle, head, data, [40, 16, 48, 14, 14, 12, 14, 18, 16],
                "attendance % = (present+late) / (sessions − permission)")
