"""First-use guide: the steps to get a new installation ready, each with a live 'done' check.

Shown automatically after the first login (until finished or skipped); can be run again from Settings.
Steps that cannot be detected (e.g. 'session times are right') are confirmed by the admin."""
import re

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from ..config import config
from ..models import (CalendarEvent, Campus, ClassGroup, Faculty, Student, Subject, Teacher, TimetableEntry, User)
from . import settings as cfgs

DONE_KEY, OK_KEY = "setup_done", "setup_ok"
DEFAULT_LATLNG = (11.5564, 104.9282)
_DEMO_T = re.compile(r"^T\d{2}[12]$")


# ----------------------------------------------------------------- demo data created by the first start
def demo_teachers(db: Session) -> list[Teacher]:
    F = {f.id: f.name_en for f in db.scalars(select(Faculty))}
    return [t for t in db.scalars(select(Teacher)) if _DEMO_T.match(t.teacher_code)
            and re.fullmatch(re.escape(F.get(t.faculty_id, "")) + r" Teacher [12]", t.name) and not t.telegram_id]


def demo_subjects(db: Session) -> list[Subject]:
    F = {f.id: f.name_en for f in db.scalars(select(Faculty))}
    return [s for s in db.scalars(select(Subject)) if s.name == f"{F.get(s.faculty_id, '')} Fundamentals"]


def demo_classes(db: Session) -> list[ClassGroup]:
    """Seeded 'Group A' (year 2) classes that have no students."""
    with_students = set(db.scalars(select(Student.class_id).distinct()))
    return [c for c in db.scalars(select(ClassGroup).where(ClassGroup.name == "Group A", ClassGroup.year == 2))
            if c.id not in with_students]


def delete_demo(db: Session) -> dict[str, int]:
    """Remove demo teachers (with their timetable/attendance), unused demo subjects and empty demo classes."""
    from . import purge
    n = {"teachers": 0, "subjects": 0, "classes": 0}
    for t in demo_teachers(db):
        purge.delete(db, "teacher", t.id)
        n["teachers"] += 1
    db.commit()
    for s in demo_subjects(db):
        if not purge.blocked(db, "subject", s.id):
            purge.delete(db, "subject", s.id)
            n["subjects"] += 1
    db.commit()
    used = set(db.scalars(select(TimetableEntry.class_id).distinct()))
    for c in demo_classes(db):
        if c.id not in used and not purge.blocked(db, "class", c.id):
            purge.delete(db, "class", c.id)
            n["classes"] += 1
    db.commit()
    return n


# ----------------------------------------------------------------- steps
def _count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


def confirmed(db: Session) -> set[str]:
    return set(filter(None, cfgs.get_text(db, OK_KEY, "").split(",")))


def confirm(db: Session, key: str, on: bool = True) -> None:
    ok = confirmed(db)
    ok = ok | {key} if on else ok - {key}
    cfgs.set_text(db, OK_KEY, ",".join(sorted(ok)))


def is_done(db: Session) -> bool:
    return cfgs.get_text(db, DONE_KEY, "") == "1"


def finish(db: Session) -> None:
    cfgs.set_text(db, DONE_KEY, "1")


def restart(db: Session) -> None:
    cfgs.set_text(db, DONE_KEY, "0")


def steps(db: Session, user: User, bot_online: bool) -> list[dict]:
    """[{key, done, auto, title, body, links, extra}] - title/body are (en, km) pairs."""
    from ..web.security import verify_password
    ok = confirmed(db)
    camp = db.scalars(select(Campus).order_by(Campus.id)).first()
    camp_moved = bool(camp) and (round(camp.lat, 4), round(camp.lng, 4)) != DEFAULT_LATLNG
    demo_t, demo_s, demo_c = demo_teachers(db), demo_subjects(db), demo_classes(db)
    demo_ids = {t.id for t in demo_t}
    real_teachers = [t for t in db.scalars(select(Teacher)) if t.id not in demo_ids]
    admins_tg = [t for t in real_teachers if t.role in ("admin", "superadmin") and t.telegram_id]
    real_classes = _count(db, ClassGroup) - len(demo_c)
    real_subjects = _count(db, Subject) - len(demo_s)
    n_students = _count(db, Student)
    n_tt = len([e for e in db.scalars(select(TimetableEntry)) if e.teacher_id not in demo_ids])
    default_pw = verify_password("ChangeMe123", user.password_hash) or verify_password(config.admin_password, user.password_hash)

    def st(key, done, auto, title, body, links=(), extra=None):
        return {"key": key, "done": bool(done) or (not auto and key in ok), "auto": auto, "title": title, "body": body,
                "links": list(links), "extra": extra or {}}

    return [
        st("welcome", False, False,
           ("Welcome to PPI Attendance", "សូមស្វាគមន៍មកកាន់ប្រព័ន្ធវត្តមាន PPI"),
           ("This guide sets up the system in about 30 minutes. Each step opens the right page; come back with the "
            "<b>Setup guide</b> button in the top bar. Green steps are done. You can leave the guide and continue later, "
            "and run it again from Settings → About &amp; Updates.<br><br>How it works: teachers check in and out in "
            "<b>Telegram</b> with their location inside the campus, take student attendance there, and students check in "
            "by scanning their QR card. Admins use this dashboard.",
            "ការណែនាំនេះជួយរៀបចំប្រព័ន្ធក្នុងរយៈពេលប្រហែល ៣០ នាទី។ ជំហាននីមួយៗបើកទំព័រដែលត្រូវការ ហើយត្រឡប់មកវិញដោយប៊ូតុង "
            "<b>Setup guide</b> នៅខាងលើ។ ជំហានពណ៌បៃតងគឺរួចរាល់។ អ្នកអាចបន្តពេលក្រោយ ឬដំណើរការម្តងទៀតពី ការកំណត់ → About។<br><br>"
            "គ្រូចុះវត្តមានចូល/ចេញក្នុង <b>តេឡេក្រាម</b> ដោយទីតាំងក្នុងបរិវេណសាលា ចុះវត្តមានសិស្ស ហើយសិស្សចុះវត្តមានដោយស្កេនកាត QR។"),
           [("Switch language / ប្តូរភាសា", "/lang/km")]),
        st("password", not default_pw, True,
           ("Change the admin password", "ប្តូរពាក្យសម្ងាត់អ្នកគ្រប់គ្រង"),
           ("The first password is the same for every installation. Change it now (at least 8 characters).",
            "ពាក្យសម្ងាត់ដំបូងដូចគ្នាគ្រប់កុំព្យូទ័រ។ សូមប្តូរវាឥឡូវនេះ (យ៉ាងតិច ៨ តួអក្សរ)។"),
           [("Settings → Security", "/settings#security")]),
        st("bot", bool(config.bot_token) and bot_online, True,
           ("Connect the Telegram bot", "ភ្ជាប់បូតតេឡេក្រាម"),
           ("In Telegram open <b>@BotFather</b>, send <span class='kbd'>/newbot</span>, choose a name, and copy the token "
            "(looks like <span class='kbd'>123456789:AA…</span>). Paste it in Settings → About &amp; Updates. "
            "The chip in the top bar turns green <b>Bot online</b> within about 30 seconds.",
            "ក្នុងតេឡេក្រាម បើក <b>@BotFather</b> ផ្ញើ <span class='kbd'>/newbot</span> ជ្រើសឈ្មោះ ហើយចម្លង token។ "
            "បិទភ្ជាប់វានៅ ការកំណត់ → About &amp; Updates។ ស្លាកខាងលើនឹងប្រែជាពណ៌បៃតង <b>Bot online</b>។"),
           [("Settings → About & Updates", "/settings#about")],
           {"token": bool(config.bot_token), "online": bot_online}),
        st("campus", camp_moved, False,
           ("Set the campus location", "កំណត់ទីតាំងសាលា"),
           ("Check-in only works inside this circle. Stand on campus and press <b>Use my current location</b> "
            "(or click the map), set the radius (150 m is typical), then <b>Save campus</b>. Add more campuses if needed.",
            "ការចុះវត្តមានដំណើរការតែក្នុងរង្វង់នេះ។ ឈរនៅសាលា ចុច <b>Use my current location</b> (ឬចុចលើផែនទី) "
            "កំណត់កាំ (ធម្មតា ១៥០ ម) រួចចុច <b>Save campus</b>។"),
           [("Settings → Campus & map", "/settings#campus")]),
        st("sessions", False, False,
           ("Check the session times", "ពិនិត្យម៉ោងសិក្សា"),
           ("Morning, afternoon and evening sessions (90 minutes each by default). Every timetable, reminder and late "
            "calculation uses these times - fix them before entering the timetable.",
            "វេនព្រឹក រសៀល និងល្ងាច (លំនាំដើម ៩០ នាទី)។ កាលវិភាគ ការរំលឹក និងការគណនាយឺត ប្រើម៉ោងទាំងនេះ។"),
           [("Settings → Sessions", "/settings#sessions")]),
        st("rules", False, False,
           ("Check the attendance rules", "ពិនិត្យច្បាប់វត្តមាន"),
           ("Late after 10 min, check-in closed after 30 min (session counts as missed, head/admin alerted), "
            "double period = one scan, reminders, student default status. The defaults suit most schools.",
            "យឺតក្រោយ ១០ នាទី បិទការចុះវត្តមានក្រោយ ៣០ នាទី ម៉ោងភ្ជាប់គ្នាចុះវត្តមានតែម្តង ការរំលឹក។"),
           [("Settings → Rules", "/settings#rules")]),
        st("test", False, False,
           ("Try it with Test mode", "សាកល្បងដោយ Test mode"),
           ("Before the timetable is ready, nobody can check in (it is not their session time). Turn on <b>Test mode</b> "
            "for a few hours: every teacher can start a session at any time (Telegram → ▶️ Start Teaching → session → class → "
            "subject → send location), students can check in to it, and you see it live on the dashboard. Test records are "
            "marked 🧪, never counted in reports, and can be deleted with one click. It switches itself off.",
            "មុនពេលមានកាលវិភាគ គ្មាននរណាអាចចុះវត្តមានបានទេ។ បើក <b>Test mode</b> រយៈពេលពីរបីម៉ោង៖ គ្រូទាំងអស់អាចចាប់ផ្តើម"
            "បង្រៀនគ្រប់ពេល (តេឡេក្រាម → ▶️ ចាប់ផ្តើមបង្រៀន) សិស្សអាចចុះវត្តមាន។ កំណត់ត្រាសាកល្បងមានសញ្ញា 🧪 មិនរាប់ក្នុង"
            "របាយការណ៍ ហើយអាចលុបបានដោយចុចម្តង។"),
           [("Settings → Test mode", "/settings#test")]),
        st("calendar", _count(db, CalendarEvent, CalendarEvent.kind == "semester") > 0, True,
           ("Enter the academic calendar", "បញ្ចូលប្រតិទិនសិក្សា"),
           ("Enter the semesters, public holidays, breaks and exam periods - or download the Excel template, let the admin "
            "office fill it and import it. On no-class days nobody gets reminders or is counted as missing.",
            "បញ្ចូលឆមាស ថ្ងៃឈប់សម្រាក វិស្សមកាល និងរយៈពេលប្រឡង ឬទាញយកគំរូ Excel ឱ្យការិយាល័យបំពេញ រួចនាំចូល។"),
           [("Academic Calendar", "/calendar")]),
        st("demo", not (demo_t or demo_s or demo_c), True,
           ("Remove the demo data", "លុបទិន្នន័យសាកល្បង"),
           ("The first start created example teachers, classes, subjects and a timetable so you can try the system. "
            "Remove them before entering your real data (a backup is made first).",
            "ការចាប់ផ្តើមដំបូងបានបង្កើតគ្រូ ថ្នាក់ មុខវិជ្ជា និងកាលវិភាគគំរូ។ សូមលុបវាមុនបញ្ចូលទិន្នន័យពិត (មានការបម្រុងទុកជាមុន)។"),
           [], {"demo": {"teachers": len(demo_t), "subjects": len(demo_s), "classes": len(demo_c)}}),
        st("structure", real_classes > 0 and real_subjects > 0, True,
           ("Add classes and subjects", "បន្ថែមថ្នាក់ និងមុខវិជ្ជា"),
           ("A class = faculty + year (1-6) + group, e.g. <i>IT · Year 2 · Group A</i>. Subjects belong to a faculty and a "
            "year (or all years). The timetable only offers subjects that match the class.",
            "ថ្នាក់ = ដេប៉ាតឺម៉ង់ + ឆ្នាំ + ក្រុម។ មុខវិជ្ជាជាប់នឹងដេប៉ាតឺម៉ង់ និងឆ្នាំ។"),
           [("Classes & Students", "/classes"), ("Subjects", "/subjects")],
           {"classes": real_classes, "subjects": real_subjects}),
        st("teachers", real_teachers and admins_tg, True,
           ("Add teachers and choose admins", "បន្ថែមគ្រូ និងជ្រើសអ្នកគ្រប់គ្រង"),
           ("Add every teacher with a unique Teacher ID (T001…), name, faculty, and photo/details if you have them. "
            "<b>Export invite links</b> and send each teacher their link: tapping it opens Telegram and links them. "
            "Set one teacher per faculty to role <b>head</b>, and yourself/staff to <b>admin</b> and join the bot: admins "
            "get leave approvals, late alerts and the daily report.",
            "បន្ថែមគ្រូទាំងអស់ជាមួយលេខកូដគ្រូ។ <b>Export invite links</b> ហើយផ្ញើតំណទៅគ្រូម្នាក់ៗ។ "
            "កំណត់គ្រូម្នាក់ក្នុងដេប៉ាតឺម៉ង់ជា <b>head</b> និងខ្លួនអ្នកជា <b>admin</b> ហើយចូលបូត។"),
           [("Teachers", "/teachers"), ("Export invite links", "/teachers/invites.xlsx")],
           {"teachers": len(real_teachers), "admins": len(admins_tg)}),
        st("students", n_students > 0, True,
           ("Import students and print QR cards", "នាំចូលសិស្ស និងបោះពុម្ពកាត QR"),
           ("Open a class → <b>Import</b> an Excel file (ID and name are enough; phone, gender, date of birth, parent and "
            "address are optional). Then <b>Print student QR cards</b>. After scanning, students register their details and "
            "photo in Telegram.",
            "បើកថ្នាក់ → <b>Import</b> ឯកសារ Excel (លេខកូដ និងឈ្មោះគឺគ្រប់គ្រាន់)។ បន្ទាប់មក <b>Print student QR cards</b>។ "
            "ក្រោយស្កេន សិស្សចុះឈ្មោះព័ត៌មាន និងរូបថតក្នុងតេឡេក្រាម។"),
           [("Classes & Students", "/classes")], {"students": n_students}),
        st("timetable", n_tt > 0, True,
           ("Enter the timetable and check it", "បញ្ចូលកាលវិភាគ ហើយពិនិត្យ"),
           ("Download the timetable template (with dropdowns), let each faculty fill one row per teacher/day/session, "
            "import it, then open <b>Schedule check</b> - it must show no double bookings. Teachers and students then see "
            "their week in Telegram (🗓 My schedule). Full instructions: docs/SCHEDULE_GUIDE.md.",
            "ទាញយកគំរូកាលវិភាគ ឱ្យដេប៉ាតឺម៉ង់នីមួយៗបំពេញ នាំចូល ហើយបើក <b>Schedule check</b>។ "
            "គ្រូ និងសិស្សមើលកាលវិភាគក្នុងតេឡេក្រាម (🗓 កាលវិភាគខ្ញុំ)។"),
           [("Timetable", "/timetable"), ("Schedule check", "/timetable/check")], {"entries": n_tt}),
        st("reports", False, False,
           ("Daily report and backups", "របាយការណ៍ប្រចាំថ្ងៃ និងការបម្រុងទុក"),
           ("Turn on the <b>daily report</b> to admins on Telegram (choose the hour). Backups run every night at 02:00 "
            "(database + photos); add a second copy on a NAS, USB or Google Drive folder in Settings → Backup.",
            "បើក <b>របាយការណ៍ប្រចាំថ្ងៃ</b> ទៅអ្នកគ្រប់គ្រងក្នុងតេឡេក្រាម។ ការបម្រុងទុកដំណើរការរៀងរាល់យប់ម៉ោង ០២:០០ "
            "បន្ថែមច្បាប់ចម្លងទីពីរនៅ ការកំណត់ → Backup។"),
           [("Daily Report", "/reports/daily"), ("Settings → Backup", "/settings#backup")]),
    ]
