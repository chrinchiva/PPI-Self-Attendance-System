"""New academic year / new semester.

History is never rewritten: every attendance row keeps the class it belonged to on that day. So:
- a NEW YEAR creates new classes (year + 1) and moves the still-active students into them; the old classes are
  archived (hidden from pickers and the timetable, still in reports with their term label);
- final-year classes graduate (students -> graduated, class archived);
- drop-outs keep their record but are marked dropped (no roster, no self check-in);
- students who change class (repeat a year, change group/shift/faculty) are moved with the placement sheet.
A NEW SEMESTER keeps the classes: mark drop-outs / moves, then import the new timetable with "replace".
"""
from __future__ import annotations

import io
from datetime import date

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import delete as sql_delete, func, select
from sqlalchemy.orm import Session

from ..models import is_real_student
from ..models import ClassGroup, Student, TimetableEntry
from . import sessions as ss

STATUSES = ("active", "dropped", "graduated")
ACTIONS = ("promote", "keep", "graduate", "archive")
MAX_YEAR = 6


def label(c: ClassGroup | None) -> str:
    """'Civil Engineering · Year 2 · Group A' (+ ' (2025-2026)' for an archived class)."""
    if c is None:
        return ""
    s = f"{c.faculty.name_en} · Year {c.year} · {c.name}"
    return s + (f" ({c.term})" if c.term and not c.active else "")


def active_classes(db: Session) -> list[ClassGroup]:
    return list(db.scalars(select(ClassGroup).where(ClassGroup.active.is_(True))
                           .order_by(ClassGroup.faculty_id, ClassGroup.year, ClassGroup.name)))


def active_counts(db: Session) -> dict[int, int]:
    return dict(db.execute(select(Student.class_id, func.count()).where(Student.status == "active", is_real_student())
                           .group_by(Student.class_id)).all())


def default_term(today: date | None = None) -> tuple[str, str]:
    """(ending term, new term) guessed from today: Oct 2026 -> ('2025-2026', '2026-2027')."""
    today = today or ss.now_local().date()
    y = today.year if today.month >= 7 else today.year - 1
    return f"{y - 1}-{y}", f"{y}-{y + 1}"


def overview(db: Session) -> list[dict]:
    """Active classes with their active students and a suggested action (top year of a faculty -> graduate)."""
    classes = active_classes(db)
    n = active_counts(db)
    top: dict[int, int] = {}
    for c in classes:
        top[c.faculty_id] = max(top.get(c.faculty_id, 0), c.year)
    out = []
    for c in classes:
        years = {k.year for k in classes if k.faculty_id == c.faculty_id}
        final = c.year >= MAX_YEAR or (len(years) > 1 and c.year == top[c.faculty_id])
        out.append({"c": c, "n": n.get(c.id, 0), "label": label(c), "suggest": "graduate" if final else "promote"})
    return out


def _archive(db: Session, c: ClassGroup, old_term: str) -> int:
    c.active = False
    c.term = c.term or (old_term or None)
    return db.execute(sql_delete(TimetableEntry).where(TimetableEntry.class_id == c.id)).rowcount or 0


def new_year(db: Session, actions: dict[int, str], old_term: str = "", new_term: str = "",
             today: date | None = None) -> dict:
    """actions: {class_id: promote|keep|graduate|archive}. Validates everything first; applies only if no errors."""
    today = today or ss.now_local().date()
    old_term, new_term = (old_term or "").strip()[:20], (new_term or "").strip()[:20]
    classes = {c.id: c for c in active_classes(db)}
    n = active_counts(db)
    errors = []
    act = {cid: actions.get(cid, "keep") for cid in classes}
    for cid, a in act.items():
        c = classes[cid]
        if a not in ACTIONS:
            errors.append(f"{label(c)}: unknown action '{a}'")
        elif a == "promote" and c.year >= MAX_YEAR:
            errors.append(f"{label(c)}: Year {MAX_YEAR} cannot be promoted - choose Graduate")
        elif a == "archive" and n.get(cid, 0):
            errors.append(f"{label(c)}: still has {n[cid]} active students - move them, mark them dropped, or choose Graduate")
    # a promoted class must not land on a class that stays active (same faculty, year + 1, name, shift)
    staying = {(c.faculty_id, c.year, c.name.strip().lower(), c.shift): c for cid, c in classes.items() if act[cid] == "keep"}
    targets: dict[tuple, ClassGroup] = {}
    for cid, c in classes.items():
        if act[cid] != "promote":
            continue
        k = (c.faculty_id, c.year + 1, c.name.strip().lower(), c.shift)
        if k in staying:
            errors.append(f"{label(c)}: '{label(staying[k])}' already exists and is kept - archive/promote it or rename one")
        if k in targets:
            errors.append(f"{label(c)} and {label(targets[k])} would both become Year {c.year + 1} {c.name}")
        targets[k] = c
    if errors:
        return {"ok": False, "errors": errors}
    res = {"ok": True, "errors": [], "promoted": 0, "graduated_classes": 0, "archived": 0, "kept": 0,
           "students_moved": 0, "students_graduated": 0, "timetable_removed": 0, "new_classes": []}
    for cid, c in classes.items():
        a = act[cid]
        if a == "keep":
            res["kept"] += 1
            continue
        studs = list(db.scalars(select(Student).where(Student.class_id == cid, Student.status == "active")))
        if a == "promote":
            nc = ClassGroup(faculty_id=c.faculty_id, name=c.name, shift=c.shift, year=c.year + 1, term=new_term or None)
            db.add(nc)
            db.flush()
            for st in studs:
                st.class_id = nc.id
            res["promoted"] += 1
            res["students_moved"] += len(studs)
            res["new_classes"].append(nc.id)
        elif a == "graduate":
            for st in studs:
                st.status, st.left_on = "graduated", today
            res["graduated_classes"] += 1
            res["students_graduated"] += len(studs)
        else:
            res["archived"] += 1
        res["timetable_removed"] += _archive(db, c, old_term)
    db.commit()
    return res


def set_status(st: Student, status: str, today: date) -> bool:
    """Change a student's status; returns True if it changed."""
    if status not in STATUSES or status == st.status:
        return False
    st.status = status
    st.left_on = None if status == "active" else today
    return True


def bulk(db: Session, student_ids: list[int], action: str, today: date | None = None) -> dict:
    """Class page bulk action. action: dropped | graduated | active | move:<class_id>."""
    today = today or ss.now_local().date()
    studs = [s for s in (db.get(Student, i) for i in student_ids) if s is not None]
    if not studs:
        return {"ok": False, "error": "Select at least one student"}
    changed = 0
    if action.startswith("move:"):
        target = db.get(ClassGroup, int(action[5:] or 0)) if action[5:].isdigit() else None
        if target is None or not target.active:
            return {"ok": False, "error": "Choose an active class to move to"}
        for s in studs:
            changed += s.class_id != target.id or s.status != "active"
            s.class_id = target.id
            set_status(s, "active", today)
    elif action in STATUSES:
        changed = sum(set_status(s, action, today) for s in studs)
    else:
        return {"ok": False, "error": "Unknown action"}
    db.commit()
    return {"ok": True, "changed": changed}


# ------------------------------------------------------------------ placement sheet
HEAD = ["student_code", "name", "current_class", "status_now", "new_class", "new_status"]


def placement_workbook(db: Session) -> bytes:
    """Every student of an active class. Fill new_class (empty = stays) and new_status (empty = unchanged)."""
    classes = active_classes(db)
    ids = [c.id for c in classes]
    wb = Workbook()
    ws = wb.active
    ws.title = "Students"
    ws.append(HEAD)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1E3A8A")
    for c in classes:
        for st in db.scalars(select(Student).where(Student.class_id == c.id, is_real_student()).order_by(Student.student_code)):
            ws.append([st.student_code, st.name, label(c), st.status, None, None])
    for col, w in zip("ABCDEF", (16, 28, 44, 12, 44, 12)):
        ws.column_dimensions[col].width = w
    ref = wb.create_sheet("Lists")
    ref.append(["classes (active)", "statuses"])
    for i in range(max(len(classes), len(STATUSES))):
        ref.append([label(classes[i]) if i < len(classes) else None, STATUSES[i] if i < len(STATUSES) else None])
    last = ws.max_row + 500
    if ids:
        dv = DataValidation(type="list", formula1=f"=Lists!$A$2:$A${len(classes) + 1}", allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"E2:E{last}")
    dv2 = DataValidation(type="list", formula1='"' + ",".join(STATUSES) + '"', allow_blank=True)
    ws.add_data_validation(dv2)
    dv2.add(f"F2:F{last}")
    help_ = wb.create_sheet("Help")
    for line in ("new_class: the class this student studies in from now on (pick from the list). Empty = stays in the current class.",
                 "new_status: active | dropped (left school) | graduated. Empty = unchanged. Moving a dropped student back sets active.",
                 "Rows that change nothing can stay - only filled cells are applied. One error = nothing is applied.",
                 "Attendance history is kept: past records stay with the class the student was in at the time."):
        help_.append([line])
    help_.column_dimensions["A"].width = 120
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def import_placement(db: Session, data: bytes, today: date | None = None) -> dict:
    today = today or ss.now_local().date()
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return {"ok": False, "errors": ["Could not read this file. Use the .xlsx placement sheet."]}
    ws = wb["Students"] if "Students" in wb.sheetnames else wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {"ok": False, "errors": ["The sheet is empty"]}
    head = [_cell(h).lower() for h in rows[0]]
    if "student_code" not in head or ("new_class" not in head and "new_status" not in head):
        return {"ok": False, "errors": ["Header must contain student_code, new_class and new_status - download the placement sheet"]}
    ix = {h: i for i, h in enumerate(head)}
    g = lambda r, k: _cell(r[ix[k]]) if k in ix and ix[k] < len(r) else ""
    C: dict[str, ClassGroup | None] = {}
    for c in active_classes(db):
        C[label(c).lower()] = c
        k = c.name.strip().lower()
        C[k] = None if k in C else c  # short name only if unique
    S = {s.student_code.lower(): s for s in db.scalars(select(Student))}
    errors, plan, seen = [], [], {}
    for n, r in enumerate(rows[1:], start=2):
        if not r or all(v in (None, "") for v in r):
            continue
        code, ncls, nst = g(r, "student_code"), g(r, "new_class"), g(r, "new_status").lower()
        if not code:
            continue
        err = []
        st = S.get(code.lower())
        if st is None:
            err.append(f"student '{code}' not found")
        if code.lower() in seen:
            err.append(f"student '{code}' is also in row {seen[code.lower()]}")
        seen[code.lower()] = n
        target = None
        if ncls:
            target = C.get(ncls.lower())
            if target is None:
                err.append(f"class '{ncls}' not found among active classes (use sheet Lists)")
        if nst and nst not in STATUSES:
            err.append(f"new_status must be {', '.join(STATUSES)}")
        if err:
            errors.append(f"row {n}: " + "; ".join(err))
        elif target is not None or nst:
            plan.append((st, target, nst))
    if errors:
        return {"ok": False, "errors": errors}
    res = {"ok": True, "errors": [], "moved": 0, "dropped": 0, "graduated": 0, "reactivated": 0, "unchanged": 0}
    for st, target, nst in plan:
        did = False
        if target is not None and target.id != st.class_id:
            st.class_id = target.id
            res["moved"] += 1
            did = True
            if not nst and st.status != "active":
                nst = "active"
        if nst and set_status(st, nst, today):
            res["reactivated" if nst == "active" else nst] += 1
            did = True
        res["unchanged"] += not did
    db.commit()
    return res
