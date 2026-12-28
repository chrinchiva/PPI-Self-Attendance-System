"""Build ONE timetable import file from PPI's printed teacher timetables.

    python tools/ppi_timetable_to_import.py

Reads (folder Documents/):
  កាលវិភាគគ្រូ26_27_Y2_5*.xlsx   sheet កាលវិភាគគ្រូរួម     (Years 2-5)
  កាលវិភាគគ្រូឆ្នាំទី១*.xlsx       sheet កាលវិភាគគ្រូឆ្នាំទី១  (Year 1)
  PPI_teachers_import.xlsx                                   (teacher IDs + Khmer names, from the HR master list)
Writes Documents/PPI_timetable_import_2026-2027.xlsx with sheets
  Help, Sessions, Teachers (only people not in the HR list), Classes, Subjects, Schedule, Review, Conflicts.
Import it on the dashboard: Timetable -> Import (one file; everything is checked first, all-or-nothing).
"""
from __future__ import annotations

import collections
import difflib
import glob
import os
import re
import sys

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

sys.path.insert(0, os.path.dirname(__file__))
import ppi_timetable_parse as P  # noqa: E402

DOCS = os.path.join(os.path.dirname(__file__), "..", "Documents")
OUT = os.path.join(DOCS, "PPI_timetable_import_2026-2027.xlsx")
SOURCES = [("*Y2_5*.xlsx", "កាលវិភាគគ្រូរួម"), ("*ឆ្នាំទី១*.xlsx", "កាលវិភាគគ្រូឆ្នាំទី១")]
# program code in the class group -> faculty (English name as in the dashboard) + Khmer
FACULTY = {"CE": "Civil Engineering", "EE": "Electricity", "ECE": "Electronic", "IT": "IT", "ACC": "Accountant",
           "MGT": "Management", "MKT": "Marketing", "ME": "Mechatronic", "ACMGMK": "Business"}
FACULTY_KM = {"Civil Engineering": "វិស្វកម្មសំណង់ស៊ីវិល", "Electricity": "អគ្គិសនី", "Electronic": "អេឡិចត្រូនិច",
              "IT": "ព័ត៌មានវិទ្យា", "Accountant": "គណនេយ្យ", "Management": "គ្រប់គ្រង", "Marketing": "ទីផ្សារ",
              "Mechatronic": "មេកាត្រូនិច", "Business": "អាជីវកម្ម"}
SESSIONS = [("morning", 1, "07:30", "09:00"), ("morning", 2, "09:00", "10:30"), ("morning", 3, "10:30", "12:00"),
            ("afternoon", 1, "14:00", "15:30"), ("afternoon", 2, "15:30", "17:00"),
            ("evening", 1, "17:30", "19:00"), ("evening", 2, "19:00", "20:30"),
            ("weekend", 1, "07:30", "09:00"), ("weekend", 2, "09:00", "10:30"), ("weekend", 3, "10:30", "12:00"),
            ("weekend", 4, "14:00", "15:30"), ("weekend", 5, "15:30", "17:00")]
CLASS_RE = re.compile(r"^([A-Z])([.'])([A-Za-z]+)(\d{2})-(\d)([A-Z]{0,2}\d?)$")
ZW = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def find(pattern: str) -> str:
    hits = [f for f in glob.glob(os.path.join(DOCS, pattern)) if not os.path.basename(f).startswith("~$")]
    if not hits:
        raise SystemExit(f"not found: Documents/{pattern}")
    return hits[0]


def kkey(s: str) -> str:
    """Khmer name key: no spaces / zero-width, one spelling for the coeng-vowel order variants."""
    s = re.sub(r"\s+", "", ZW.sub("", str(s or "")))
    for a, b in (("ុិ", "៊ិ"), ("ុី", "៊ី"), ("ុឹ", "៊ឹ"), ("ុឺ", "៊ឺ")):
        s = s.replace(a, b)
    return s


def room_of(s: str) -> str:
    return re.sub(r"\s+", "", ZW.sub("", P.km(s)))


def subj_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def main() -> None:
    rows, notes = [], []
    for pat, sheet in SOURCES:
        f = find(pat)
        ws = load_workbook(f, read_only=True, data_only=True)[sheet]
        r, n = P.parse_sheet(ws, os.path.basename(f))
        rows += r
        notes += n
    review: list[tuple[str, str, str]] = []  # (topic, item, detail)
    for n in notes:
        review.append(("source cell", n.split(":")[0], n))

    # ---- teachers: HR list (code, Latin name, Khmer name, faculty)
    hr = load_workbook(find("PPI_teachers_import.xlsx"), read_only=True, data_only=True).worksheets[0]
    hrows = list(hr.iter_rows(values_only=True))
    hx = {k: i for i, k in enumerate(hrows[0])}
    HR = {kkey(r[hx["name_km"]]): r for r in hrows[1:] if r[hx["name_km"]]}

    # ---- class codes: normalise, fix 'D.ME03-2' -> 'D.ME03-2B' when only one sibling group exists
    codes = collections.Counter(c for x in rows for c in x.classes)
    info = {}
    for c in codes:
        m = CLASS_RE.match(c.replace(" ", ""))
        info[c] = m.groups() if m else None
    fixed = {}
    for c, g in info.items():
        if g and not g[5]:
            sib = [k for k, h in info.items() if h and h[:5] == g[:5] and h[5]]
            if len(sib) == 1:
                fixed[c] = sib[0]
                review.append(("class code", c, f"no group letter - taken as {sib[0]} (the only group of {c}) - {codes[c]} session(s)"))
    for c, g in info.items():
        if g is None:
            review.append(("class code", c, "could not read the class code - its sessions are in Conflicts"))

    def cls_meta(code: str):
        g = info.get(code)
        if not g:
            return None
        fac = FACULTY.get(g[2].upper())
        return {"faculty": fac, "year": int(g[4])} if fac else None

    # ---- teacher matching
    tea_fac = collections.defaultdict(collections.Counter)
    for x in rows:
        for c in x.classes:
            m = cls_meta(fixed.get(c, c))
            if m:
                tea_fac[x.teacher][m["faculty"]] += 1
    T, new_teachers = {}, []
    for name in sorted({x.teacher for x in rows}):
        k = kkey(name)
        main_fac = tea_fac[name].most_common(1)[0][0] if tea_fac[name] else "Business"
        if k in HR:
            r = HR[k]
            T[name] = (str(r[hx["teacher_code"]]), r[hx["name"]])
            if r[hx["name_km"]] != name:
                review.append(("teacher name", name, f"= {r[hx['name_km']]} ({r[hx['teacher_code']]}) - same letters, other typing"))
            continue
        best, score = None, 0.0
        for hk, r in HR.items():
            s = difflib.SequenceMatcher(None, k, hk).ratio()
            if s > score:
                best, score = r, s
        if best is not None and (score >= 0.88 or (score >= 0.75 and best[hx["faculty"]] == main_fac)):
            T[name] = (str(best[hx["teacher_code"]]), best[hx["name"]])
            review.append(("teacher name", name, f"timetable spelling -> HR list: {best[hx['name_km']]} "
                                                 f"{best[hx['name']]} ({best[hx['teacher_code']]}, {best[hx['faculty']]}) "
                                                 f"similarity {score:.2f} - please confirm"))
        else:
            code = f"EXT{len(new_teachers) + 1:03d}"
            T[name] = (code, name)
            new_teachers.append((code, name, main_fac))
            review.append(("teacher name", name, f"NOT in the HR master list -> new teacher {code} ({main_fac}). "
                                                 "Change the ID to the real one later (Teachers -> edit)."))

    # ---- subjects: one spelling per faculty + year
    spell = collections.defaultdict(collections.Counter)
    for x in rows:
        for c in x.classes:
            m = cls_meta(fixed.get(c, c))
            if m:
                spell[(m["faculty"], m["year"], subj_key(x.subject))][x.subject] += 1
    subj_name = {k: v.most_common(1)[0][0] for k, v in spell.items()}
    for k, v in spell.items():
        if len(v) > 1:
            review.append(("subject name", subj_name[k], f"{k[0]} Y{k[1]}: spellings {dict(v)} -> using '{subj_name[k]}'"))

    # ---- schedule rows + conflict checks (same rules as the dashboard import)
    sched, conflicts, seen_c, seen_t, seen_r, shifts = [], [], {}, {}, {}, collections.defaultdict(collections.Counter)
    done = set()
    for x in rows:
        tcode, tname = T[x.teacher]
        sess = f"{x.shift} {x.number}"
        for c0 in x.classes:
            c = fixed.get(c0, c0)
            m = cls_meta(c)
            src = f"{x.sheet}!row {x.row} ({x.teacher})"
            if not m:
                conflicts.append([tcode, x.teacher, x.day, sess, c0, x.subject, room_of(x.room), "unknown class code", src])
                continue
            label = f"{m['faculty']} · Year {m['year']} · {c}"
            subject = subj_name[(m["faculty"], m["year"], subj_key(x.subject))]
            room = room_of(x.room)
            key = (tcode, x.day, sess, label)
            if key in done:
                continue  # same session printed twice
            ck, tk, rk = (label, x.day, sess), (tcode, x.day, sess), (room, x.day, sess)
            if ck in seen_c and seen_c[ck][:2] != (tcode, subject):
                o = seen_c[ck]
                conflicts.append([tcode, x.teacher, x.day, sess, label, subject, room,
                                  f"class already has {o[1]} with {o[2]} in this session", src])
                continue
            if tk in seen_t and seen_t[tk][:2] != (subject, room):
                o = seen_t[tk]
                conflicts.append([tcode, x.teacher, x.day, sess, label, subject, room,
                                  f"teacher already teaches {o[0]} in room {o[1]} ({o[2]}) in this session", src])
                continue
            if room and rk in seen_r and seen_r[rk][0] != tcode:
                review.append(("room", room, f"{x.day} {sess}: also used by {seen_r[rk][1]} - room left empty for "
                                             f"{x.teacher} / {c} (please check)"))
                room = ""
            done.add(key)
            seen_c.setdefault(ck, (tcode, subject, x.teacher))
            seen_t.setdefault(tk, (subject, room, label))
            if room:
                seen_r.setdefault(rk, (tcode, x.teacher))
            shifts[(m["faculty"], m["year"], c)][x.shift] += 1
            sched.append([tcode, tname, x.day, sess, label, subject, room])

    # ---- class shift: weekend if only Sat/Sun sessions, else the most used regular shift
    classes = []
    for (fac, yr, c), cnt in sorted(shifts.items()):
        regular = {k: v for k, v in cnt.items() if k != "weekend"}
        sh = max(regular, key=regular.get) if regular else "weekend"
        classes.append([fac, FACULTY_KM.get(fac, ""), yr, c, sh, sum(cnt.values())])
    subjects = sorted({(r[4].split(" · ")[0], int(r[4].split(" · ")[1].split()[1]), r[5]) for r in sched})

    # ---- write
    wb = Workbook()
    hdr = lambda ws: [setattr(c, "font", Font(bold=True, color="FFFFFF")) or setattr(c, "fill", PatternFill("solid", fgColor="1E3A8A")) for c in ws[1]]
    h = wb.active
    h.title = "Help"
    for line in (
        "PPI timetable 2026-2027 (semester 1) - import file for the attendance dashboard",
        "បើកផ្ទាំងគ្រប់គ្រង -> Timetable -> Import -> ជ្រើសឯកសារនេះ -> Import (ពិនិត្យទាំងអស់មុន បើមានកំហុសមួយ មិនដាក់បញ្ចូលអ្វីទាំងអស់)",
        "Dashboard -> Timetable -> Import -> choose this file -> Import. Everything is checked first; one error = nothing imported.",
        "Sheets: Sessions (session times), Teachers (people not in the HR list), Classes (group, year, shift), Subjects, Schedule.",
        "Review = decisions taken automatically (name spellings, class codes, rooms). Conflicts = rows NOT imported - fix them by hand.",
        "Before importing: teachers from the HR list must already be imported (Teachers -> Import teachers from Excel).",
        "Joint classes (one teacher, same subject and room, 2 groups together) are imported as one row per group.",
    ):
        h.append([line])
    h.column_dimensions["A"].width = 140
    ws = wb.create_sheet("Sessions")
    ws.append(["shift", "number", "start", "end"])
    for s in SESSIONS:
        ws.append(list(s))
    hdr(ws)
    from app.services.teacher_io import COLS as TCOLS  # noqa: E402 (needs the project root on sys.path)
    ws = wb.create_sheet("Teachers")
    ws.append(TCOLS)
    for code, name, fac in new_teachers:
        row = {"teacher_code": code, "name": name, "name_km": name, "faculty": fac, "faculty_km": FACULTY_KM.get(fac),
               "role": "teacher", "note": "Not in the HR master list - found in the 2026-2027 timetable. Check name and ID."}
        ws.append([row.get(c) for c in TCOLS])
    hdr(ws)
    ws = wb.create_sheet("Classes")
    ws.append(["faculty", "faculty_km", "year", "class", "shift", "sessions_per_week (info)"])
    for r in classes:
        ws.append(r)
    hdr(ws)
    ws = wb.create_sheet("Subjects")
    ws.append(["faculty", "year", "subject", "subject_km", "code"])
    for fac, yr, s in subjects:
        ws.append([fac, yr, s, None, None])
    hdr(ws)
    ws = wb.create_sheet("Schedule")
    ws.append(["teacher_code", "teacher_name (info)", "day", "session", "class", "subject", "room"])
    for r in sorted(sched, key=lambda r: (r[0], ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].index(r[2]), r[3])):
        ws.append(r)
    hdr(ws)
    ws = wb.create_sheet("Review")
    ws.append(["topic", "item", "detail"])
    for r in review:
        ws.append(list(r))
    hdr(ws)
    ws = wb.create_sheet("Conflicts")
    ws.append(["teacher_code", "teacher", "day", "session", "class", "subject", "room", "why not imported", "source"])
    for r in conflicts:
        ws.append(r)
    hdr(ws)
    for w in wb.worksheets[1:]:
        for col in "ABCDEFGHI":
            w.column_dimensions[col].width = 22
    wb["Schedule"].column_dimensions["E"].width = 44
    wb["Review"].column_dimensions["C"].width = 120
    wb.save(OUT)
    print(f"OK {OUT}")
    print(f"sessions {len(sched)} · classes {len(classes)} · subjects {len(subjects)} · teachers {len(T)} "
          f"(new {len(new_teachers)}) · review {len(review)} · conflicts {len(conflicts)}")


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    main()
