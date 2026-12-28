"""Parse PPI's printed teacher timetables (one block per teacher, Khmer) into flat session rows.

Block layout (both the Year 1 file and the Year 2-5 file):
  'លោកគ្រូ <name>' / 'អ្នកគ្រូ <name>'      teacher
  time row  '០៧ម៉៣០-០៩ម៉០០' in column A       session start-end
  columns B..G = Mon..Sat (regular shift), H = Sat, I = Sun (weekend shift)
  a filled cell = 3 rows: room (time row), subject (+1), class group (+2)
"""
from __future__ import annotations

import re
from dataclasses import dataclass

KM_DIGITS = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")
TITLES = ("លោកគ្រូ", "អ្នកគ្រូ", "លោកស្រី", "លោក", "អ្នក", "កញ្ញា", "គ្រូ")
TIME_RE = re.compile(r"^\s*(\d{1,2})\s*ម៉?\s*(\d{2})\s*[-–]\s*(\d{1,2})\s*ម៉?\s*(\d{2})\s*$")
# regular shift sessions by start time; weekend: morning 3 + afternoon 2
REGULAR = {"07:30": ("morning", 1), "09:00": ("morning", 2), "10:30": ("morning", 3),
           "14:00": ("afternoon", 1), "15:30": ("afternoon", 2), "17:30": ("evening", 1), "19:00": ("evening", 2)}
WEEKEND = {"07:30": 1, "09:00": 2, "10:30": 3, "14:00": 4, "15:30": 5}
DAY_COLS = {1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat"}  # 0-based column index -> day
WEEKEND_COLS = {7: "Sat", 8: "Sun"}
# class group: B.CE20-4A, B'CE21-4B, D'CE32-2B, B.AcMgMk23-1 ...
CLASS_RE = re.compile(r"^([A-Z])\s*([.'’])\s*([A-Za-z]+)\s*(\d{2})\s*-\s*(\d)\s*([A-Z]?)$")
PROGRAMS = {"CE": "Civil Engineering", "EE": "Electricity", "ECE": "Electronic", "IT": "IT", "ACC": "Accountant",
            "AC": "Accountant", "MGT": "Management", "MG": "Management", "MKT": "Marketing", "MK": "Marketing"}


def text(v) -> str:
    return "" if v is None else re.sub(r"\s+", " ", str(v)).strip()


def km(s: str) -> str:
    return s.translate(KM_DIGITS)


def teacher_name(cell: str) -> str | None:
    s = text(cell)
    for t in TITLES:
        if s.startswith(t + " ") or (s.startswith(t) and len(s) > len(t) + 1 and t in ("លោកគ្រូ", "អ្នកគ្រូ")):
            return s[len(t):].strip()
    return None


def time_of(cell) -> tuple[str, str] | None:
    m = TIME_RE.match(km(text(cell)))
    if not m:
        return None
    a, b, c, d = m.groups()
    return f"{int(a):02d}:{b}", f"{int(c):02d}:{d}"


def split_classes(s: str) -> list[str]:
    """'B'CE23-2B&D'CE32-2B' -> two groups; normalises the apostrophe."""
    s = text(s).replace("’", "'").replace("‘", "'")
    return [p.strip() for p in re.split(r"\s*[&+,/]\s*", s) if p.strip()]


def class_like(code: str) -> bool:
    return bool(re.match(r"^[A-Z]\s*[.'’]\s*[A-Za-z]+\s*\d{2}\s*-\s*\d", code))


def class_info(code: str) -> dict | None:
    m = CLASS_RE.match(code.replace(" ", ""))
    if not m:
        return None
    level, mark, prog, gen, year, grp = m.groups()
    return {"level": level, "mark": mark, "prog": prog, "gen": gen, "year": int(year), "group": grp,
            "faculty": PROGRAMS.get(prog.upper())}


@dataclass
class Row:
    file: str
    sheet: str
    row: int
    teacher: str
    day: str
    weekend: bool
    start: str
    end: str
    shift: str
    number: int
    room: str
    subject: str
    classes: list[str]
    raw_class: str


def parse_sheet(ws, fname: str) -> tuple[list[Row], list[str]]:
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    out, notes = [], []
    teacher = None
    for i, r in enumerate(rows):
        a = r[0] if r else None
        nm = teacher_name(a) if isinstance(a, str) else None
        if nm:
            teacher = nm
            continue
        tm = time_of(a)
        if not tm or teacher is None:
            continue
        for c in range(1, min(len(r), 9)):
            cell = text(r[c])
            if not cell or cell in ("-", "—"):
                continue
            room = cell.strip("[]() ")
            subj = text(rows[i + 1][c]) if i + 1 < len(rows) and c < len(rows[i + 1]) else ""
            cls = text(rows[i + 2][c]) if i + 2 < len(rows) and c < len(rows[i + 2]) else ""
            weekend = c in WEEKEND_COLS
            day = WEEKEND_COLS.get(c) or DAY_COLS.get(c)
            if weekend:
                n = WEEKEND.get(tm[0])
                shift = "weekend"
            else:
                shift, n = REGULAR.get(tm[0], (None, None))
            where = f"{ws.title}!{chr(65 + c)}{i + 1}"
            if n is None:
                notes.append(f"{where}: {teacher}: time {tm[0]}-{tm[1]} is not a known session ({'weekend' if weekend else 'regular'})")
                continue
            if not cls and subj and all(class_like(x) for x in split_classes(subj)):  # no room: subject on the time row
                notes.append(f"{where}: {teacher} {day} {tm[0]}: no room written - imported without room")
                room, subj, cls = "", cell, subj
            if not subj or not cls:
                notes.append(f"{where}: {teacher} {day} {tm[0]}: incomplete cell (room='{room}', subject='{subj}', class='{cls}')")
                continue
            out.append(Row(fname, ws.title, i + 1, teacher, day, weekend, tm[0], tm[1], shift, n, km(room), subj,
                           split_classes(cls), cls))
    return out, notes
