"""Excel import/export of teacher teaching schedules (timetable)."""
import io
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..models import Teacher, SessionSlot, ClassGroup, Subject, TimetableEntry
from . import sessions as ss

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
HEAD = ["teacher_code", "teacher_name (info)", "day", "session", "class", "subject", "room"]


def class_label(c: ClassGroup) -> str:
    """Unique readable class name: 'Civil Engineering · Year 2 · Group A'."""
    return f"{c.faculty.name_en} · Year {c.year} · {c.name}"


def slot_key(s: SessionSlot) -> str:
    return f"{s.shift} {s.number}"  # e.g. "morning 1"


def _style(ws, widths):
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1D4ED8")
        c.alignment = Alignment(horizontal="center")
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w
    ws.freeze_panes = "A2"


def build_workbook(db: Session, with_data: bool) -> bytes:
    """with_data=False -> sample template with 2 example rows; True -> current timetable."""
    T = {t.id: t for t in db.scalars(select(Teacher).order_by(Teacher.teacher_code))}
    slots = list(db.scalars(select(SessionSlot).order_by(SessionSlot.start)))
    S = {s.id: s for s in slots}
    C = {c.id: c for c in db.scalars(select(ClassGroup))}
    J = {s.id: s for s in db.scalars(select(Subject))}
    wb = Workbook()
    ws = wb.active
    ws.title = "Schedule"
    ws.append(HEAD)
    if with_data:
        for e in db.scalars(select(TimetableEntry).order_by(TimetableEntry.teacher_id, TimetableEntry.weekday, TimetableEntry.slot_id)):
            ws.append([T[e.teacher_id].teacher_code, T[e.teacher_id].name, DAYS[e.weekday], slot_key(S[e.slot_id]),
                       class_label(C[e.class_id]), J[e.subject_id].name, e.room or ""])
    else:  # sample rows from real values so they validate
        t0, c0, j0 = next(iter(T.values()), None), next((c for c in C.values() if c.active), None), next(iter(J.values()), None)
        if t0 and c0 and j0 and slots:
            ws.append([t0.teacher_code, t0.name, "Mon", slot_key(slots[0]), class_label(c0), j0.name, "Lab 1"])
            ws.append([t0.teacher_code, t0.name, "Wed", slot_key(slots[1] if len(slots) > 1 else slots[0]), class_label(c0), j0.name, ""])
    _style(ws, [14, 24, 8, 14, 28, 30, 10])
    # dropdowns so admins cannot mistype
    for col, vals_ref in (("C", '"' + ",".join(DAYS) + '"'), ("D", f"=Lists!$B$2:$B${len(slots) + 1}")):
        dv = DataValidation(type="list", formula1=vals_ref, allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}2000")
    ref = wb.create_sheet("Lists")
    ref.append(["teachers", "sessions", "classes", "subjects"])
    C = {k: v for k, v in C.items() if v.active}  # archived classes (old years) are not offered
    for i in range(max(len(T), len(slots), len(C), len(J))):
        ref.append([list(T.values())[i].teacher_code + " " + list(T.values())[i].name if i < len(T) else None,
                    slot_key(slots[i]) if i < len(slots) else None,
                    class_label(list(C.values())[i]) if i < len(C) else None,
                    f"{list(J.values())[i].name}" if i < len(J) else None])
    _style(ref, [34, 16, 32, 32])
    help_ = wb.create_sheet("Help")
    for line in ["Fill sheet 'Schedule' - one row per teaching session of a teacher.",
                 "teacher_code: Teacher ID (see Lists). day: Mon..Sun. session: e.g. 'morning 1' (see Lists).",
                 "class / subject must match names in Lists exactly. room optional.",
                 "Import checks conflicts (same teacher/class/room in the same day+session) and reports every bad row."]:
        help_.append([line])
    help_.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


PACKAGE_SHEETS = ("Sessions", "Teachers", "Classes", "Subjects")


def _hdr(ws) -> tuple[list, dict]:
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h or "").strip().lower() for h in (rows[0] if rows else [])]
    return rows[1:], {h: i for i, h in enumerate(head) if h}


def _v(r, ix, k) -> str:
    i = ix.get(k)
    if i is None or i >= len(r) or r[i] is None:
        return ""
    v = r[i]
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _import_package(db: Session, wb, data: bytes) -> tuple[list[str], dict]:
    """Optional sheets before Schedule: Sessions, Teachers, Classes, Subjects. Flushes only (caller commits/rolls back)."""
    from datetime import time as dtime
    from ..models import Faculty
    from . import subject_io, teacher_io
    errors, info = [], {}
    if "Sessions" in wb.sheetnames:
        rows, ix = _hdr(wb["Sessions"])
        have = {(s.shift, s.number): s for s in db.scalars(select(SessionSlot))}
        n_set = 0
        for n, r in enumerate(rows, start=2):
            sh, num, a, b = _v(r, ix, "shift").lower(), _v(r, ix, "number"), _v(r, ix, "start"), _v(r, ix, "end")
            if not sh:
                continue
            try:
                st, en = dtime.fromisoformat(a[:5].zfill(5)), dtime.fromisoformat(b[:5].zfill(5))
                assert sh in ss.SHIFTS and num.isdigit() and en > st
            except Exception:
                errors.append(f"Sessions row {n}: need shift ({', '.join(ss.SHIFTS)}), number, start, end as HH:MM")
                continue
            s = have.get((sh, int(num)))
            if s is None:
                s = SessionSlot(shift=sh, number=int(num), start=st, end=en)
                db.add(s)
                have[(sh, int(num))] = s
                n_set += 1
            elif (s.start, s.end) != (st, en):
                s.start, s.end = st, en
                n_set += 1
        info["sessions_set"] = n_set
    if "Teachers" in wb.sheetnames and wb["Teachers"].max_row > 1:
        r = teacher_io.import_workbook(db, data, create_faculties=True, commit=False, sheet="Teachers")
        if not r["ok"]:
            errors += [f"Teachers: {e}" for e in r["errors"]]
        else:
            info["teachers_added"], info["teachers_updated"] = r["added"], r["updated"]
    if "Classes" in wb.sheetnames:
        rows, ix = _hdr(wb["Classes"])
        F = {f.name_en.strip().lower(): f for f in db.scalars(select(Faculty))}
        added = updated = 0
        for n, r in enumerate(rows, start=2):
            fn, yr, nm, sh = _v(r, ix, "faculty"), _v(r, ix, "year"), _v(r, ix, "class"), (_v(r, ix, "shift") or "morning").lower()
            if not nm and not fn:
                continue
            if not (fn and nm and yr.isdigit() and 1 <= int(yr) <= 6 and sh in ss.SHIFTS):
                errors.append(f"Classes row {n}: need faculty, year 1-6, class and shift ({', '.join(ss.SHIFTS)})")
                continue
            f = F.get(fn.lower())
            if f is None:
                f = Faculty(name_en=fn, name_km=_v(r, ix, "faculty_km") or fn)
                db.add(f)
                db.flush()
                F[fn.lower()] = f
            c = db.scalar(select(ClassGroup).where(ClassGroup.active.is_(True), ClassGroup.faculty_id == f.id,
                                                   ClassGroup.year == int(yr), ClassGroup.name == nm))
            if c is None:
                db.add(ClassGroup(faculty_id=f.id, year=int(yr), name=nm, shift=sh))
                added += 1
            elif c.shift != sh:
                c.shift = sh
                updated += 1
        db.flush()
        info["classes_added"], info["classes_updated"] = added, updated
    if "Subjects" in wb.sheetnames:
        r = subject_io.import_workbook(db, data, commit=False)
        if not r["ok"]:
            errors += [f"Subjects: {e}" for e in r["errors"]]
        else:
            info["subjects_added"] = r["added"]
    return errors, info


def import_workbook(db: Session, data: bytes, replace: bool = False) -> dict:
    """Validate every row first; apply only if there are NO errors (all-or-nothing).
    A 'package' workbook may also carry sheets Sessions / Teachers / Classes / Subjects; they are applied first,
    in the same transaction, and rolled back if anything fails."""
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    info: dict = {}
    if any(n in wb.sheetnames for n in PACKAGE_SHEETS):
        perr, info = _import_package(db, wb, data)
        if perr:
            db.rollback()
            return {"ok": False, "errors": perr, "added": 0}
    ws = wb["Schedule"] if "Schedule" in wb.sheetnames else wb.active
    T = {t.teacher_code.lower(): t for t in db.scalars(select(Teacher))}
    S = {slot_key(s).lower(): s for s in db.scalars(select(SessionSlot))}
    C, dup = {}, set()
    for c0 in db.scalars(select(ClassGroup).where(ClassGroup.active.is_(True))):
        k = c0.name.strip().lower()
        if k in C:
            dup.add(k)  # same short name in several faculties/years -> must use the full label
        C[k] = c0
        C[class_label(c0).lower()] = c0
    J: dict[str, list] = {}
    for sj in db.scalars(select(Subject)):
        J.setdefault(sj.name.strip().lower(), []).append(sj)
    errors, rows, seen = [], [], {}
    for n, r in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not r or all(v in (None, "") for v in r[:6]):
            continue
        code, _, day, sess, cls, sub, room = (list(r) + [None] * 7)[:7]
        err = []
        t = T.get(str(code or "").strip().lower())
        s = S.get(str(sess or "").strip().lower())
        ck = str(cls or "").strip().lower()
        c = None if ck in dup else C.get(ck)
        if ck in dup:
            err.append(f"class '{cls}' exists in several faculties/years - use the full name from sheet Lists")
        cands = J.get(str(sub or "").strip().lower(), [])
        j = None
        if cands and c is not None:  # same subject name can exist per year/faculty: best match for THIS class
            fit = [x for x in cands if x.faculty_id == c.faculty_id and x.year in (0, c.year)]
            fit.sort(key=lambda x: (x.year != c.year,))  # exact year first, then "all years"
            j = fit[0] if fit else None
            if not j and cands:
                err.append(f"subject '{sub}' does not exist for {c.faculty.name_en} year {c.year}")
        elif cands:
            j = cands[0]
        d = DAYS.index(str(day).strip()[:3].title()) if str(day or "").strip()[:3].title() in DAYS else None
        for ok, msg in ((t, "unknown teacher_code"), (s, "unknown session"), (c or ck in dup, "unknown class"),
                        (bool(cands), "unknown subject"),
                        (d is not None, "day must be Mon..Sun")):
            if ok is None or ok is False:
                err.append(msg)
        if not err:
            wp = ss.weekend_problem(c.shift, s.shift, d)
            if wp:
                err.append(wp)
        if not err:
            room = (str(room).strip() or None) if room else None
            # joint class: the same teacher teaches 2+ groups together (same subject, same room) -> allowed
            for who, key, tag in (("teacher", ("t", t.id, d, s.id), (j.name.strip().lower(), room)), ("class", ("c", c.id, d, s.id), None),
                                  ("room", ("r", room, d, s.id) if room else None, t.id)):
                if key and key in seen:
                    if tag is not None and seen[key][1] == tag:
                        continue
                    err.append(f"{who} conflict with row {seen[key][0]}")
                elif key:
                    seen[key] = (n, tag)
            if not err:
                rows.append((t.id, d, s.id, c.id, j.id, room))
        if err:
            errors.append(f"Row {n}: " + "; ".join(err))
    if errors:
        db.rollback()
        return {"ok": False, "errors": errors, "added": 0}
    if replace:
        for e in db.scalars(select(TimetableEntry)):
            db.delete(e)
        db.flush()
    added = skipped = 0
    for tid, d, sid, cid, jid, room in rows:
        jname = db.get(Subject, jid).name.strip().lower()
        exists = any(db.get(Subject, e.subject_id).name.strip().lower() != jname for e in db.scalars(select(TimetableEntry).where(
            TimetableEntry.class_id != cid, TimetableEntry.teacher_id == tid, TimetableEntry.weekday == d,
            TimetableEntry.slot_id == sid)))  # teacher busy with another subject (a joint class is fine)
        clash = db.scalar(select(TimetableEntry).where(
            TimetableEntry.class_id == cid, TimetableEntry.weekday == d, TimetableEntry.slot_id == sid))
        if exists or clash:
            skipped += 1  # already present (or occupied by another entry): never silently overwrite
            continue
        db.add(TimetableEntry(teacher_id=tid, weekday=d, slot_id=sid, class_id=cid, subject_id=jid, room=room))
        added += 1
    db.commit()
    return {"ok": True, "errors": [], "added": added, "skipped": skipped, **info}
