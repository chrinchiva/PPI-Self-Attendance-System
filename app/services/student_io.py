"""Students for ALL classes in one Excel file: one sheet per class (sheet name = class), plus an index sheet.

Import: new student IDs are added to the sheet's class; an existing ID in the same class gets its empty fields
filled in (nothing is overwritten); an ID that already belongs to another class is an error (use the placement
sheet to move students). Everything is checked first - one error = nothing imported.
"""
from __future__ import annotations

import io
import re

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import is_real_student
from ..models import ClassGroup, Student
from . import profiles as prof, student_self as ssf

COLS = ["student_code", "name", "phone", "gender", "date_of_birth", "parent_name", "parent_phone", "address", "email"]
INDEX = "Classes"
HELP = "Help"
_BAD = re.compile(r"[\\/*?:\[\]]")


def _active(db: Session) -> list[ClassGroup]:
    return list(db.scalars(select(ClassGroup).where(ClassGroup.active.is_(True))
                           .order_by(ClassGroup.faculty_id, ClassGroup.year, ClassGroup.name)))


def sheet_names(classes: list[ClassGroup]) -> dict[int, str]:
    """Class id -> sheet name: the class name when it is unique and valid, otherwise 'C<id> <name>'."""
    count: dict[str, int] = {}
    for c in classes:
        count[c.name.strip().lower()] = count.get(c.name.strip().lower(), 0) + 1
    out, used = {}, set()
    for c in classes:
        n = _BAD.sub("-", c.name.strip()).strip("'")[:31]
        if count[c.name.strip().lower()] > 1 or not n or n.lower() in used or n.lower() in (INDEX.lower(), HELP.lower()):
            n = _BAD.sub("-", f"C{c.id} {c.name.strip()}").strip("'")[:31]
        used.add(n.lower())
        out[c.id] = n
    return out


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def workbook(db: Session, with_data: bool = False) -> bytes:
    classes = _active(db)
    names = sheet_names(classes)
    wb = Workbook()
    h = wb.active
    h.title = HELP
    for line in (
        "Students for every class - one sheet per class (the sheet name is the class).",
        "សិស្សគ្រប់ថ្នាក់ - មួយសន្លឹកសម្រាប់ថ្នាក់នីមួយៗ (ឈ្មោះសន្លឹក = ឈ្មោះថ្នាក់)។",
        "Required: student_code (unique ID) and name. Optional: phone, gender (M/F or ប្រុស/ស្រី), "
        "date_of_birth (31/05/2006), parent_name, parent_phone, address, email.",
        "Fill only the classes you have; empty sheets are ignored. Do not rename the sheets.",
        "Import: Classes -> Students of all classes -> Import. One error = nothing imported.",
        "Existing students: empty fields are filled in, nothing is overwritten. To move a student to another class "
        "use Classes -> New year / semester -> placement sheet.",
        "After importing: print the QR cards on each class page so students link their Telegram.",
    ):
        h.append([line])
    h.column_dimensions["A"].width = 130
    idx = wb.create_sheet(INDEX)
    idx.append(["sheet", "class", "faculty", "year", "shift", "class_id", "students now"])
    for c in classes:
        n = len(db.scalars(select(Student.id).where(Student.class_id == c.id, Student.status == "active", is_real_student())).all())
        idx.append([names[c.id], c.name, c.faculty.name_en, c.year, c.shift, c.id, n])
    for col, w in zip("ABCDEFG", (24, 24, 28, 6, 10, 9, 12)):
        idx.column_dimensions[col].width = w
    for c in classes:
        ws = wb.create_sheet(names[c.id])
        ws.append(COLS)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1E3A8A")
        if with_data:
            for s in db.scalars(select(Student).where(Student.class_id == c.id, Student.status == "active", is_real_student())
                                .order_by(Student.student_code)):
                ws.append([s.student_code, s.name, s.phone, s.gender, s.dob, s.parent_name, s.parent_phone, s.address, s.email])
        dv = DataValidation(type="list", formula1='"M,F,ប្រុស,ស្រី"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add("D2:D500")
        for col, w in zip("ABCDEFGHI", (14, 28, 14, 8, 14, 24, 14, 30, 24)):
            ws.column_dimensions[col].width = w
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_workbook(db: Session, data: bytes) -> dict:
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return {"ok": False, "errors": ["Could not read this file. Use the .xlsx students template."]}
    classes = _active(db)
    by_sheet = {v.lower(): k for k, v in sheet_names(classes).items()}
    if INDEX in wb.sheetnames:  # the index written with the file wins (survives a later class rename)
        for r in list(wb[INDEX].iter_rows(values_only=True))[1:]:
            if r and r[0] and len(r) > 5 and str(r[5] or "").isdigit():
                by_sheet[str(r[0]).strip().lower()] = int(r[5])
    C = {c.id: c for c in classes}
    S = {s.student_code.lower(): s for s in db.scalars(select(Student))}
    errors, plan, seen, classes_with_rows = [], [], {}, set()
    for ws in wb.worksheets:
        if ws.title in (HELP, INDEX):
            continue
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2 or not any(any(_cell(v) for v in r) for r in rows[1:] if r):
            continue
        cid = by_sheet.get(ws.title.strip().lower())
        if cid not in C:
            errors.append(f"sheet '{ws.title}': no active class with this name (do not rename the sheets)")
            continue
        head = [_cell(h).lower() for h in rows[0]]
        if "student_code" not in head or "name" not in head:
            errors.append(f"sheet '{ws.title}': first row must be the column names (student_code, name, ...)")
            continue
        ix = {h: i for i, h in enumerate(head)}
        g = lambda r, k: (r[ix[k]] if k in ix and ix[k] < len(r) else None)
        for n, r in enumerate(rows[1:], start=2):
            if not r or not any(_cell(v) for v in r):
                continue
            code, name = _cell(g(r, "student_code")), _cell(g(r, "name"))
            err = []
            if not code:
                err.append("student_code is empty")
            if not name:
                err.append("name is empty")
            if code and code.lower() in seen:
                err.append(f"student_code {code} also in {seen[code.lower()]}")
            old = S.get(code.lower()) if code else None
            if old is not None and old.class_id != cid:
                k = db.get(ClassGroup, old.class_id)
                err.append(f"student_code {code} is already in class {k.name if k else old.class_id} "
                           "(move students with the placement sheet)")
            raw_dob = g(r, "date_of_birth")
            dob = prof.parse_day(raw_dob)
            if _cell(raw_dob) and dob is None:
                err.append(f"date_of_birth '{_cell(raw_dob)}' - use 31/05/2006")
            raw_g = _cell(g(r, "gender"))
            gen = prof.gender(raw_g)
            if raw_g and gen is None:
                err.append(f"gender '{raw_g}' - use M / F / ប្រុស / ស្រី")
            if code:
                seen[code.lower()] = f"sheet '{ws.title}' row {n}"
            if err:
                errors.append(f"sheet '{ws.title}' row {n}: " + "; ".join(err))
                continue
            vals = {"phone": _cell(g(r, "phone")) or None, "gender": gen, "dob": dob,
                    "parent_name": _cell(g(r, "parent_name")) or None, "parent_phone": _cell(g(r, "parent_phone")) or None,
                    "address": _cell(g(r, "address")) or None, "email": _cell(g(r, "email")) or None}
            plan.append((cid, code, name, old, vals))
            classes_with_rows.add(cid)
    if errors:
        return {"ok": False, "errors": errors}
    added = filled = unchanged = 0
    for cid, code, name, old, vals in plan:
        if old is None:
            db.add(Student(student_code=code, name=name, class_id=cid, invite_token=ssf.new_token(), **vals))
            added += 1
            continue
        ch = [k for k, v in vals.items() if v and not getattr(old, k)]
        for k in ch:
            setattr(old, k, vals[k])
        filled += bool(ch)
        unchanged += not ch
    db.commit()
    return {"ok": True, "errors": [], "added": added, "updated": filled, "unchanged": unchanged,
            "classes": len(classes_with_rows)}
