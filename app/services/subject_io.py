"""Subjects via Excel: sample template, export (all or one department), import (add new, update existing)."""
from __future__ import annotations

import io

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Faculty, Subject

COLS = ["faculty", "year", "subject", "subject_km", "code"]
HELP = ["faculty / department: English name exactly as in sheet Lists",
        "year: 1-6, or 0 / empty / 'all' = every year of that faculty",
        "subject: name in Latin (required) - the same faculty + year + subject is updated, not duplicated",
        "subject_km: Khmer name (optional)", "code: subject code, e.g. EE101 (optional)",
        "One error = nothing is imported. Empty cells never erase existing data."]


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def workbook(db: Session, with_data: bool, faculty_id: int = 0) -> bytes:
    facs = list(db.scalars(select(Faculty).order_by(Faculty.name_en)))
    wb = Workbook()
    ws = wb.active
    ws.title = "Subjects"
    ws.append(COLS)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1E3A8A")
    if with_data:
        q = select(Subject).order_by(Subject.faculty_id, Subject.year, Subject.name)
        if faculty_id:
            q = q.where(Subject.faculty_id == faculty_id)
        for s in db.scalars(q):
            ws.append([s.faculty.name_en, s.year or "all", s.name, s.name_km, s.code])
    elif facs:
        f = facs[0]
        ws.append([f.name_en, 1, "Basic Electricity", "អគ្គិសនីមូលដ្ឋាន", "EL101"])
        ws.append([f.name_en, 2, "Technical Drawing", "គំនូរបច្ចេកទេស", "EL201"])
        ws.append([f.name_en, "all", "Soft Skills", "ជំនាញទន់", ""])
    for col, w in zip("ABCDE", (32, 8, 40, 40, 12)):
        ws.column_dimensions[col].width = w
    ref = wb.create_sheet("Lists")
    ref.append(["faculties / departments", "years"])
    years = ["all", 1, 2, 3, 4, 5, 6]
    for i in range(max(len(facs), len(years))):
        ref.append([facs[i].name_en if i < len(facs) else None, years[i] if i < len(years) else None])
    ref.column_dimensions["A"].width = 40
    if facs:
        dv = DataValidation(type="list", formula1=f"=Lists!$A$2:$A${len(facs) + 1}", allow_blank=False)
        ws.add_data_validation(dv)
        dv.add("A2:A3000")
    dv2 = DataValidation(type="list", formula1='"all,1,2,3,4,5,6"', allow_blank=True)
    ws.add_data_validation(dv2)
    dv2.add("B2:B3000")
    h = wb.create_sheet("Help")
    for line in HELP:
        h.append([line])
    h.column_dimensions["A"].width = 100
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_workbook(db: Session, data: bytes, commit: bool = True) -> dict:
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return {"ok": False, "errors": ["Could not read this file. Use the .xlsx subject template."]}
    ws = wb["Subjects"] if "Subjects" in wb.sheetnames else wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {"ok": False, "errors": ["The sheet is empty"]}
    head = [_cell(h).lower() for h in rows[0]]
    if "faculty" not in head or "subject" not in head:
        return {"ok": False, "errors": ["Header must contain faculty and subject - download the sample"]}
    ix = {h: i for i, h in enumerate(head)}
    g = lambda r, k: _cell(r[ix[k]]) if k in ix and ix[k] < len(r) else ""
    F = {}
    for f in db.scalars(select(Faculty)):
        F[f.name_en.strip().lower()] = f
        if f.name_km:
            F.setdefault(f.name_km.strip().lower(), f)
    have = {(s.faculty_id, s.year, s.name.strip().lower()): s for s in db.scalars(select(Subject))}
    errors, plan, seen = [], [], {}
    for n, r in enumerate(rows[1:], start=2):
        if not r or all(v in (None, "") for v in r):
            continue
        err = []
        fac, yr, name = g(r, "faculty"), g(r, "year").lower(), g(r, "subject")
        f = F.get(fac.lower())
        if not f:
            err.append(f"unknown faculty '{fac}' (use sheet Lists)")
        if not name:
            err.append("subject is required")
        year = 0
        if yr not in ("", "0", "all", "every"):
            if yr.isdigit() and 1 <= int(yr) <= 6:
                year = int(yr)
            else:
                err.append("year must be 1-6 or all")
        if not err:
            key = (f.id, year, name.lower())
            if key in seen:
                err.append(f"same subject as row {seen[key]}")
            seen[key] = n
        if err:
            errors.append(f"row {n}: " + "; ".join(err))
        else:
            plan.append((key, f, year, name, g(r, "subject_km") or None, g(r, "code") or None))
    if errors:
        return {"ok": False, "errors": errors}
    added = updated = unchanged = 0
    for key, f, year, name, km, code in plan:
        s = have.get(key)
        if s is None:
            db.add(Subject(faculty_id=f.id, year=year, name=name, name_km=km, code=code))
            added += 1
            continue
        ch = False
        for attr, v in (("name_km", km), ("code", code)):
            if v and getattr(s, attr) != v:
                setattr(s, attr, v)
                ch = True
        updated += ch
        unchanged += not ch
    db.commit() if commit else db.flush()
    return {"ok": True, "errors": [], "added": added, "updated": updated, "unchanged": unchanged}
