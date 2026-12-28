"""Convert the PPI HR staff master list (sheet DATASTAFF) into the teacher import file.

    python tools/staff_masterlist_to_import.py  Documents/20260707-2_MasterListStaffPPI.xlsx  [output.xlsx]

Then: dashboard -> Teachers -> Import teachers from Excel. Re-run with a newer master list at any time:
existing teachers (same civil-servant ID) are updated, new ones added.

Mapping (decided with the admin):
  Teacher ID  = civil-servant ID (អត្តលេខមន្រ្តី)
  department  -> faculty (existing English names) / office unit (created on import); Marketing = new faculty
  role        = Director + deputies -> admin; Dean (ព្រឹទ្ធបុរស) and office head (ប្រធានផ្នែក) -> head; others -> teacher
The national ID card number is NOT copied (the attendance system does not need it)."""
import sys
from collections import Counter
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.services.teacher_io import COLS  # noqa: E402

DEPT = {  # HR department (Khmer) -> (faculty name in the app, Khmer name)
    "មហាវិទ្យាល័យអគ្គិសនី": ("Electricity", "មហាវិទ្យាល័យអគ្គិសនី"),
    "មហាវិទ្យាល័យសំណង់ស៊ីវិល": ("Civil Engineering", "មហាវិទ្យាល័យសំណង់ស៊ីវិល"),
    "មហាវិទ្យាល័យគណនេយ្យ និងហិរញ្ញវត្ថុ": ("Accountant", "មហាវិទ្យាល័យគណនេយ្យ និងហិរញ្ញវត្ថុ"),
    "មហាវិទ្យាល័យបច្ចេកវិទ្យាព័ត៌មាន": ("IT", "មហាវិទ្យាល័យបច្ចេកវិទ្យាព័ត៌មាន"),
    "មហាវិទ្យាល័យអេឡិចត្រូនិក": ("Electronic", "មហាវិទ្យាល័យអេឡិចត្រូនិក"),
    "មហាវិទ្យាល័យគ្រប់គ្រង": ("Management", "មហាវិទ្យាល័យគ្រប់គ្រង"),
    "មហាវិទ្យាល័យម៉ាឃីតធីង": ("Marketing", "មហាវិទ្យាល័យម៉ាឃីតធីង"),
    "ថ្នាក់ដឹកនាំ": ("Leadership", "ថ្នាក់ដឹកនាំ"),
    "ផ្នែករដ្ឋបាល បុគ្គលិក និងហិរញ្ញវត្ថុ": ("Administration, Personnel & Finance Office", "ផ្នែករដ្ឋបាល បុគ្គលិក និងហិរញ្ញវត្ថុ"),
    "ផ្នែកអប់រំ": ("Education Office", "ផ្នែកអប់រំ"),
    "ផ្នែកអភិវឌ្ឍកម្មវិធីសិក្សា និងធានាគុណភាពផ្ទៃក្នុង": ("Curriculum Development & Quality Assurance Office",
                                                       "ផ្នែកអភិវឌ្ឍកម្មវិធីសិក្សា និងធានាគុណភាពផ្ទៃក្នុង"),
    "ផ្នែកទំនាក់ទំនងឧស្សាហកម្ម ផែនការអភិវឌ្ឍ និងអប់រំជំនាញទន់": ("Industry Relations, Planning & Soft Skills Office",
                                                              "ផ្នែកទំនាក់ទំនងឧស្សាហកម្ម ផែនការអភិវឌ្ឍ និងអប់រំជំនាញទន់"),
}
ADMIN_POS = ("នាយកវិទ្យាស្ថាន", "នាយករងវិទ្យាស្ថាន", "នាយិការងវិទ្យាស្ថាន")
HEAD_POS = ("ព្រឹទ្ធបុរស", "ប្រធានផ្នែក")
POS_EN = {"គ្រូបង្រៀនកម្រិតឧត្តម": "Higher-education lecturer", "គ្រូបង្រៀនកម្រិតមូលដ្ឋាន": "Basic-level teacher",
          "ព្រឹទ្ធបុរស": "Dean", "ព្រឹទ្ធបុរសរង": "Vice dean", "ប្រធានផ្នែក": "Head of office", "អនុប្រធានផ្នែក": "Deputy head of office",
          "នាយកវិទ្យាស្ថាន": "Director", "នាយករងវិទ្យាស្ថាន": "Deputy director", "នាយិការងវិទ្យាស្ថាន": "Deputy director",
          "លេខាធិការរដ្ឋបាល": "Administrative secretary"}
# columns of DATASTAFF (row 1 = headers)
C_DEPT, C_ID, C_KM, C_LATIN, C_PHONE, C_GENDER, C_POS, C_DOB, C_HIRE, C_PERM, C_EMAIL = 1, 2, 3, 4, 5, 7, 9, 10, 11, 12, 13


def role_of(pos: str) -> str:
    pos = (pos or "").strip()
    if pos in ADMIN_POS:
        return "admin"
    return "head" if pos in HEAD_POS else "teacher"


def convert(src: Path, dst: Path) -> dict:
    ws = load_workbook(src, read_only=True, data_only=True).worksheets[0]
    out = Workbook()
    o = out.active
    o.title = "Teachers"
    o.append(COLS)
    stats, unknown = Counter(), Counter()
    for i, r in enumerate(ws.iter_rows(values_only=True)):
        if i == 0 or not r or not r[C_ID]:
            continue
        dept = str(r[C_DEPT] or "").strip()
        if dept not in DEPT:
            unknown[dept] += 1
            continue
        fac_en, fac_km = DEPT[dept]
        pos = str(r[C_POS] or "").strip()
        perm = r[C_PERM]
        note = f"Permanent civil servant since {perm:%d/%m/%Y} (តាំងស៊ុប)" if hasattr(perm, "strftime") else None
        phone = "".join(ch for ch in str(r[C_PHONE] or "") if ch.isdigit() or ch == "+") or None
        role = role_of(pos)
        o.append([str(r[C_ID]).strip(), str(r[C_LATIN] or "").strip(), str(r[C_KM] or "").strip(), fac_en, fac_km, role,
                  str(r[C_GENDER] or "").strip(), r[C_DOB], phone, str(r[C_EMAIL] or "").strip() or None,
                  f"{pos} / {POS_EN[pos]}" if pos in POS_EN else pos, None, None, r[C_HIRE], None, note])
        stats[fac_en] += 1
        stats["role:" + role] += 1
    for c in o[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1D4ED8")
    for row in o.iter_rows(min_row=2):
        for idx in (7, 13):  # date_of_birth, hire_date
            row[idx].number_format = "dd/mm/yyyy"
    for i, w in enumerate((14, 24, 20, 34, 40, 9, 8, 13, 13, 30, 40, 10, 10, 13, 10, 44), 1):
        o.column_dimensions[o.cell(1, i).column_letter].width = w
    o.freeze_panes = "C2"
    out.save(dst)
    return {"rows": o.max_row - 1, "stats": stats, "unknown": unknown}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src.with_name("PPI_teachers_import.xlsx")
    res = convert(src, dst)
    print(f"{res['rows']} teachers -> {dst}")
    for k, v in sorted(res["stats"].items()):
        print(f"  {v:4}  {k}")
    if res["unknown"]:
        print("NOT converted (unknown department - add it to DEPT):", dict(res["unknown"]))
