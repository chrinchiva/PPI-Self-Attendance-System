"""Excel import / export of teachers (staff list).

One row per teacher, matched by teacher_code: new codes are added, existing teachers are updated with the values
given (empty cells never erase anything). Faculties are matched by English or Khmer name; unknown ones are created
when create_faculties is on. All rows are checked first - nothing is saved if a row is wrong."""
import io
import re
import secrets

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Faculty, Teacher
from . import profiles

COLS = ["teacher_code", "name", "name_km", "faculty", "faculty_km", "role", "gender", "date_of_birth", "phone", "email",
        "position", "degree", "specialty", "hire_date", "address", "note"]
REQUIRED = ("teacher_code", "name", "faculty")
ROLES = ("teacher", "head", "admin")
HELP = {
    "teacher_code": "Required. Unique ID (e.g. civil-servant ID). Used in the timetable Excel.",
    "name": "Required. Name in Latin letters (shown in reports and Telegram).",
    "name_km": "Name in Khmer.",
    "faculty": "Required. Faculty / office in English - an existing one, or a new one (created on import).",
    "faculty_km": "Faculty / office name in Khmer (used when the faculty is created).",
    "role": "teacher | head (faculty head: leave approvals, late alerts) | admin (everything + daily report). Empty = teacher for new, unchanged for existing.",
    "gender": "male / female (ប្រុស / ស្រី, M / F).",
    "date_of_birth": "Date, or 31/05/1980.",
    "phone": "Phone number.", "email": "Email.", "position": "Position / title.", "degree": "Highest degree.",
    "specialty": "Specialty / subjects.", "hire_date": "Date started work.", "address": "Address.", "note": "Free note.",
}


def _cell(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    return s or None


def _phone(v) -> str | None:
    s = _cell(v)
    if not s:
        return None
    digits = re.sub(r"[^\d+]", "", s)
    return digits or s


def template(db: Session, with_data: bool = False) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Teachers"
    ws.append(COLS)
    if with_data:
        for t in db.scalars(select(Teacher).order_by(Teacher.faculty_id, Teacher.teacher_code)):
            ws.append([t.teacher_code, t.name, t.name_km, t.faculty.name_en, t.faculty.name_km, t.role, t.gender, t.dob, t.phone,
                       t.email, t.position, t.degree, t.specialty, t.hire_date, t.address, t.note])
    for c in ws[1]:
        c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1D4ED8"), Alignment(horizontal="center")
    for i, w in enumerate((14, 26, 22, 28, 30, 9, 9, 13, 14, 28, 26, 20, 20, 13, 30, 30), 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = w
    ws.freeze_panes = "C2"
    for col, vals in (("F", ROLES), ("G", ("male", "female"))):
        dv = DataValidation(type="list", formula1='"' + ",".join(vals) + '"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}3000")
    for col in ("H", "N"):
        for row in ws.iter_rows(min_row=2, min_col=ord(col) - 64, max_col=ord(col) - 64):
            for c in row:
                c.number_format = "dd/mm/yyyy"
    h = wb.create_sheet("Help")
    h.append(["column", "meaning"])
    for k in COLS:
        h.append([k, HELP[k]])
    h.append([])
    h.append(["faculties now", ", ".join(f.name_en for f in db.scalars(select(Faculty).order_by(Faculty.id)))])
    h.column_dimensions["A"].width, h.column_dimensions["B"].width = 16, 110
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_workbook(db: Session, data: bytes, create_faculties: bool = True, commit: bool = True,
                    sheet: str | None = None) -> dict:
    """-> {ok, errors, added, updated, unchanged, faculties_created}. commit=False: flush only (caller commits)."""
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {"ok": False, "errors": ["The file is empty."], "added": 0}
    head = [str(c or "").strip().lower() for c in rows[0]]
    missing = [c for c in REQUIRED if c not in head]
    if missing:
        return {"ok": False, "errors": [f"Missing column(s): {', '.join(missing)}. Use the template (first row = column names)."],
                "added": 0}
    idx = {c: head.index(c) for c in COLS if c in head}
    fac = {}
    for f in db.scalars(select(Faculty)):
        fac[f.name_en.strip().lower()] = f
        if f.name_km:
            fac[f.name_km.strip().lower()] = f
    errors, parsed, seen, new_fac = [], [], {}, {}
    for n, row in enumerate(rows[1:], start=2):
        if not row or not any(_cell(v) for v in row):
            continue
        g = lambda c: row[idx[c]] if c in idx and idx[c] < len(row) else None
        code, name, fname = _cell(g("teacher_code")), _cell(g("name")), _cell(g("faculty"))
        bad = []
        if not code:
            bad.append("teacher_code is empty")
        elif code in seen:
            bad.append(f"teacher_code {code} also on row {seen[code]}")
        if not name:
            bad.append("name is empty")
        if not fname:
            bad.append("faculty is empty")
        elif fname.lower() not in fac and fname.lower() not in new_fac:
            if create_faculties:
                new_fac[fname.lower()] = (fname, _cell(g("faculty_km")) or "")
            else:
                bad.append(f"unknown faculty '{fname}'")
        role = (_cell(g("role")) or "").lower()
        if role and role not in ROLES:
            bad.append(f"role must be {', '.join(ROLES)}")
        gen_raw = _cell(g("gender"))
        gen = profiles.gender(gen_raw)
        if gen_raw and not gen:
            bad.append(f"gender '{gen_raw}' not understood")
        dates = {}
        for c in ("date_of_birth", "hire_date"):
            raw = g(c)
            d = profiles.parse_day(raw)
            if _cell(raw) and not d:
                bad.append(f"{c} '{_cell(raw)}' is not a date (use 31/05/1980)")
            dates[c] = d
        if bad:
            errors.append(f"row {n}: " + "; ".join(bad))
            continue
        seen[code] = n
        parsed.append({"code": code, "name": name, "fname": fname.lower(), "role": role or None, "gender": gen,
                       "dob": dates["date_of_birth"], "hire_date": dates["hire_date"], "name_km": _cell(g("name_km")),
                       "phone": _phone(g("phone")), "email": _cell(g("email")), "position": _cell(g("position")),
                       "degree": _cell(g("degree")), "specialty": _cell(g("specialty")), "address": _cell(g("address")),
                       "note": _cell(g("note"))})
    if errors:
        return {"ok": False, "errors": errors, "added": 0}
    for key, (en, km) in new_fac.items():
        f = Faculty(name_en=en[:100], name_km=km[:150])
        db.add(f)
        db.flush()
        fac[key] = f
    added = updated = unchanged = 0
    for p in parsed:
        t = db.scalar(select(Teacher).where(Teacher.teacher_code == p["code"]))
        fields = {k: p[k] for k in ("name", "name_km", "gender", "dob", "hire_date", "phone", "email", "position", "degree",
                                    "specialty", "address", "note") if p[k] is not None}
        fields["faculty_id"] = fac[p["fname"]].id
        if p["role"]:
            fields["role"] = p["role"]
        if t is None:
            db.add(Teacher(teacher_code=p["code"], invite_token=secrets.token_urlsafe(9), role=p["role"] or "teacher",
                           **{k: v for k, v in fields.items() if k != "role"}))
            added += 1
            continue
        changed = [k for k, v in fields.items() if getattr(t, k) != v]
        for k in changed:
            setattr(t, k, fields[k])
        updated += bool(changed)
        unchanged += not changed
    db.commit() if commit else db.flush()
    return {"ok": True, "errors": [], "added": added, "updated": updated, "unchanged": unchanged,
            "faculties_created": [en for en, _ in new_fac.values()]}
