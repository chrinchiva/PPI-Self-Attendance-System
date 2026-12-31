# PPI Teacher Attendance System

Telegram bot (teachers) + web dashboard (admin). Status: M1-M3 done + new UI. Pending: reports/PDF, Google Drive & Synology
upload, rotating QR, user roles on the web.

## Install / upgrade (Windows)
1. First time: `py -m venv venv`, then `copy .env.example .env` and put your **BOT_TOKEN** in `.env`.
2. Every time you unzip a new version over the old folder (KEEP your `.env` and the `data` folder):
   `venv\Scripts\pip install -r requirements.txt`  (the database upgrades itself, nothing is lost).
3. Run `start.bat` -> bot + web start, browser opens http://127.0.0.1:8000
   Login `admin` / `ChangeMe123` (change it: Settings > Security).

## First-time setup (10 minutes)
1. **Settings > Campus & map**: open the tab, press *Use my current location* while standing on campus (or click the map /
   search the place), set the radius, *Save campus*. Check-in only works inside this circle.
2. **Settings > Sessions**: check start/end times (morning start 07:00 is an assumption).
3. **Classes & Students**, **Subjects**: add classes, import students from Excel (ID, Name, Phone).
4. **Timetable > Download blank template**: give it to the admin/faculty, fill one row per teacher/day/session
   (dropdowns prevent typos), then **Import**. Bad rows are listed and nothing is applied until all rows are valid.
5. **Teachers**: add teachers (Teacher ID, name, faculty). Press **Copy invite** and send each teacher their link
   (or **Export invite links (Excel)**). Teacher taps the link -> Telegram opens -> linked and approved automatically
   (links are single-use; turn auto-approve off in Settings > Rules if you want to approve by hand).
6. Mark one teacher per faculty as role `head` and yourself/staff as `admin` (Teachers > name > Role) to get Telegram
   leave approvals and the in-Telegram admin settings.

## What teachers see in Telegram
- Pop-up list of **today's classes** (from the timetable): ⚪ not started / 🟢 teaching / ✅ done. Tap one -> send location
  -> started. Every step has **Cancel**.
- **Students**: tap names to cycle ✅ present -> ❌ absent -> 🕒 late -> 📝 permission, *All present*, *Submit*, then a
  1-tap issue survey. Teachers can only edit their own class sessions, until the lock time (Settings > Rules).
- **Leave**: type -> date -> days -> reason; head/admin get Approve/Reject buttons (or approve on the web); teacher is notified.
- Automatic reminders: before the session, not-checked-in (also to the head), end of session (check-out + student attendance).
- **Settings**: language, reminders; admins can change late minutes, radius, etc. right inside Telegram.

## Reliability
- Auto-migration of the database on every start; SQLite WAL; nightly backup 02:00 (`data/backups`, last 30) + *Backup now*.
- Rotating logs in `data/logs`. Errors never crash the bot/web (friendly message + log). Forgotten check-outs auto-close.
- Login lock after 5 wrong attempts, 8-hour session timeout, cross-site POST blocked, passwords hashed (scrypt).

## Telegram location limits
Telegram's location button can be spoofed with fake-GPS apps. Mitigations: freshness and forwarded-location checks, accuracy
and same-coordinate flags, distance shown on the dashboard/map. Stronger options later: Mini App with browser geolocation, rotating QR.

## Tests
`python -m pytest -q`  (160 tests)

## M3.1 additions
- **Classes have a Year (1-6)** and are grouped by faculty; **subjects belong to faculty + year** (or "All years"). The timetable only offers subjects that match the class's faculty and year.
- **Search boxes** on teachers, classes, subjects, students, attendance, leave and audit; year chips and faculty filters on classes/subjects.
- **Bot status chip** (top bar, every page) - green "Bot online @name" or blinking red "Bot OFFLINE". The bot writes a heartbeat every 20 s; offline after 75 s of silence. The dashboard also shows a red banner when offline.
- **Student QR**: Classes -> open class -> "Print student QR cards". Each student scans their card, Telegram opens, START links the phone (single-use; "Reset QR" for a lost phone). Students then press "Check in" and share their live location; it is accepted only inside the campus radius and only while the teacher's session is open. Self check-ins show a 📍 and the distance in the teacher's list and in the admin view.
- Setting `student_default_absent`: when on, students start as absent and are marked present only by check-in or by the teacher.
- **Map fix**: the old "Access blocked" came from the Referrer-Policy header; now `strict-origin-when-cross-origin`. The map offers Street / Street (OSM) / Satellite and falls back automatically if a provider is blocked.
- Upgrade: `pip install -r requirements.txt` (adds `segno`), then start as usual. Existing classes get their year from the name ("Year 2 ..."), otherwise Year 1 - edit on the Classes page.

## Install as a Windows program (v3.2)
Download `PPI-Attendance-Setup-x.y.z.exe` from the GitHub Releases page and run it (no Python needed).
Start menu / desktop icon -> the dashboard opens in your browser and a tray icon (near the clock) keeps the web server and
the Telegram bot running; right-click it for *Open dashboard / Check for updates / Quit*.
First run: sign in `admin / ChangeMe123`, then **Settings -> About & Updates**: paste the Telegram bot token and your GitHub repository.
See `RELEASING.md` to build and publish versions.

## v3.3 - Reports, storage options
- **Reports** (sidebar): *Teachers* = teaching time per teacher with date range (today / week / month / all / custom), grouping (total / day / week / month), filters (faculty, teacher, class, subject) and sorting. *Students* = attendance per student, lecture (subject), teacher, month or class, with attendance %.
- Export **Excel** or **PDF** (Khmer + English), or **Send to admin on Telegram** (admins = teachers with role Admin who joined the bot). Optional automatic weekly/monthly send (Reports -> Calculation & automatic sending).
- Teaching time is **settable**: scheduled window only (late deducted, overtime not counted - default), actual check-in..out, or full scheduled length; minimum minutes; "1 period = N minutes".
- **Backup destinations** (Settings -> Backup): local (always), another folder (Synology drive, Google Drive for desktop, USB) and Synology WebDAV. See `deploy/WHERE_TO_RUN.md` (PC vs NAS) and `Dockerfile` / `docker-compose.yml` to run on a Synology NAS.

## v3.4 - Double periods, too-late rule, profiles, academic calendar, daily report
- **Double period = one scan**: same teacher + class + subject in consecutive sessions (e.g. Morning 1 + 2) -> the teacher checks in once; the record covers both sessions, check-out/auto-close/reports use the end of the 2nd session. Switch off in Settings -> Rules.
- **Too late = blocked**: more than 30 min (Settings -> Rules -> *Too late*) after the start, check-in is refused and head/admins are alerted. In a double period the teacher can still start the 2nd part. Admins can add a manual record with a reason.
- **Teachers edit their own information and classes** (Verify Info -> *Teachers: edit & verify*): while an admin keeps editing open, teachers who are not verified yet can change their name, information and weekly classes in Telegram (add, change, remove; conflicts are refused). Closing the switch or verifying the teacher stops it. All changes are in the Audit Log.
- **Sample students** (Classes -> *Sample students & QR*): set a number of QR cards per class (Student 1..N), print them, and real students scan one and enter their own name, ID, phone, photo... They can change it until an admin verifies it; then it is locked. After that only admins can change it (the student cannot even send a change request); **Verify and lock** / **Unlock** is also on every student page and in the class bulk actions. Cards nobody scanned are not counted in attendance.
- **Early check-in limit**: a class can be started from 15 min before its start (Settings -> Rules -> *Earliest check-in*, 0 = no limit). In Telegram the teacher sees only the class to start now (👉) or being taught; **📋 View all today's classes** / **🙈 Hide other classes** switches to the whole day.
- **On time / late alerts**: reminder before the session, "starts now", "you are late", last call 5 min before check-in closes, "missed". The check-in reply says 🟢 on time or ⚠️ late N min, and the faculty head + admins get late / blocked alerts.
- **Teacher profile**: gender, date of birth, email, address, position, degree, specialty, hire date, note, photo (web upload, or the teacher sends it in Telegram via 👤 My profile).
- **Student registration**: after scanning the QR card the bot asks gender, date of birth, phone, parent/guardian, parent phone, address and a photo (steps can be skipped; **📝 Complete registration** to finish later). Admins can edit everything on the student page or import it from Excel (extra columns).
- **Academic Calendar** (sidebar): semesters, holidays, breaks, exam periods (whole institute or one faculty), month view, Excel template + import. No-class days have no reminders and nobody is counted missing.
- **Daily Report** (sidebar): on time / late / missed / on leave / students per class; Excel; send to admins on Telegram now or automatically every day at a set hour.
- **Schedules**: 🗓 My schedule in the bot for teachers and students, weekly schedule on teacher/student pages, search box in the top bar, and **Timetable -> Schedule check** (double bookings, teachers/classes without schedule, not on Telegram, registration progress). How to collect schedules: `docs/SCHEDULE_GUIDE.md`.
- Upgrade: install as usual; the database adds the new columns and the calendar table by itself.

## v3.4.1 - First-use guide, Test mode
- **First-use guide** (📘): opens after the first login (also once after upgrading) and walks through 14 steps in Khmer + English: password, Telegram bot, campus, sessions, rules, test mode, academic calendar, remove demo data, classes/subjects, teachers + admins, students + QR cards, timetable + schedule check, daily report + backup. Steps tick green by themselves when done; a top-bar chip brings you back. Run it again: Settings -> About & Updates -> *Run the first-use guide again*.
- **Test mode** (Settings -> 🧪 Test mode, or Telegram admin settings): for 1 h - 3 days every teacher can start any session at any time (no timetable needed, holidays and the 30-min limit ignored, repeatable), optionally from outside the campus. Test records are marked 🧪, never counted in reports or the daily report, late/missed alerts are paused, and *Delete all test records* cleans up. It switches itself off.

## v3.5 - Teacher import, new year / semester, verify info, news & events
- **Teacher import from Excel** (Teachers -> *Import teachers from Excel*): new IDs are added, existing IDs updated, empty cells never erase; missing faculties/units can be created. Template and current-data export included. `tools/staff_masterlist_to_import.py` converts the HR staff master list.
- **New academic year / semester** (Classes -> *New year / semester*): per class *Promote* (new class one year up gets the active students, old class archived with its term label), *Graduate*, *Archive* or *Keep*. A **placement sheet** (Excel) moves students who repeat or change class and marks drop-outs; on a class page tick students -> *Move to…* / *Mark dropped out*. Attendance history always stays with the class of that day; a backup is made before each step. Dropped / graduated students are left out of rosters, QR cards, self check-in and announcements.
- **Verify information** (🪪 Verify Info): the bot sends each person their own stored data with *✅ Correct* / *✏️ Something is wrong*; corrections are listed for the admin (and sent to admins in Telegram). Ask everyone, one faculty, one class, or one person from their page. *Relink Telegram* on the person's page for a lost phone / new account.
- **News & events** (📢): send an announcement to everyone, teachers, students, heads, a faculty or a class, optionally with a date added to the academic calendar (*📢 Announce* button on each calendar event). Teachers and students see upcoming events and recent news with **📅 Events & news** in the bot. Messages are queued and sent by the bot (~20/s); delivery counts and blocked users are shown.
- Search also finds Khmer names, email, parent name and shows Telegram / verified / dropped status.
- **Weekend shift (Sat & Sun)**: classes can be *Weekend (Sat & Sun)*. They get their own sessions (5 by default, 07:30-16:30; edit, add or delete them in Settings -> Session times), their timetable shows only Saturday and Sunday, and the timetable/Excel import refuses weekday rows for them. Weekend sessions appear in Telegram only on Saturday and Sunday.
- **Subjects**: sample Excel template, export (all or one department), import (same faculty + year + subject is updated, not duplicated), optional subject code and Khmer name, department chips with counts, search by name / Khmer name / code, move a subject to another department.
- **One-file timetable import**: the timetable import also accepts sheets *Sessions* (times), *Teachers* (new people), *Classes* (faculty, year, group, shift) and *Subjects* in the same workbook, applied together with *Schedule* in one transaction (all-or-nothing). Joint classes (one teacher, same subject and room, several groups at once) are allowed. `tools/ppi_timetable_to_import.py` converts PPI's printed teacher timetables (Year 1 + Years 2-5) into such a file, with *Review* (automatic decisions) and *Conflicts* (rows to fix by hand) sheets.
- **Student import for all classes** (Classes page): one Excel file with a sheet per active class. Download the empty template or the current data, fill it in and import it in one go.
- **Restore old data** (Settings -> Backup): import a backup `.zip` from another computer or pick one from the list. It is checked first, the current data is backed up, then everything is replaced in one step.
- **Student change requests**: after registration (or once verified) students cannot overwrite their information. In the bot, *My profile -> Request a change* sends one new value (gender, date of birth, phone, parent, address, email, photo); an admin approves or rejects it in Verify Info -> Corrections and the student is told. ID, name and class are admin-only. Changing any verified information, by anyone, removes the *Verified* mark (class moves and photos do not).
