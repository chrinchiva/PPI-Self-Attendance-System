# How to collect the study schedule so every teacher and student sees the right information

The bot shows each teacher **🗓 My schedule** and each student **🗓 My schedule** (their class timetable).
Both come from ONE source: the **Timetable** in the dashboard. If the timetable is right, everyone's schedule
is right, reminders arrive at the right time and the daily report counts missed sessions correctly.

## The order matters (do it once per semester)

| Step | Who | Where in the dashboard | Why |
|---|---|---|---|
| 1. Sessions (times) | Admin | Settings → Sessions | Every schedule refers to "morning 1", "afternoon 2"… Fix the times first. |
| 2. Academic calendar | Admin office | **Academic Calendar** | Semesters, holidays, exam weeks. No reminders and no "missed" on those days. |
| 3. Faculties, classes, subjects | Admin | Classes & Students, Subjects | A class = faculty + year + group. Subjects belong to a faculty and year. |
| 4. Teachers | Admin | Teachers | Each teacher needs a unique **Teacher ID** (e.g. T001). The schedule uses this ID. |
| 5. Students | Admin / students | Classes → class → Import Excel | Student ID + name are enough; the rest can come from the students (step 8). |
| 6. Timetable | Each faculty | Timetable → Download template → Import | One row per teacher / day / session. |
| 7. Check | Admin | Timetable → **Schedule check** | Must show no red items before you announce the schedule. |
| 8. Teachers and students join | Everyone | Teacher invite links / student QR cards | They open the bot, check **🗓 My schedule** and report mistakes. |

## Step 2 - Academic calendar from the admin office
1. **Academic Calendar → Download template**. One row per entry:
   `name | type | start | end | faculty | note`. Types: `semester`, `holiday`, `break`, `exam`, `event`.
2. Enter every **semester** (teaching term). Once a semester exists, days outside all semesters have no classes.
3. Enter public holidays, breaks, and exam periods. Leave *faculty* empty for the whole institute, or write the
   exact faculty name for faculty-only exams.
4. **Import**. If one row is wrong, nothing is imported and the wrong rows are listed. Fix them and import again.

## Step 6 - Collect the timetable from each faculty
1. **Timetable → Download blank template (with dropdowns)**. The *Lists* sheet holds the valid teacher IDs,
   sessions, classes and subjects. The *day* and *session* columns have dropdowns, so people can't type them wrong.
2. Send the file to each faculty head. Ask them to fill **one row per teacher, per day, per session**:
   - `teacher_code`: exactly as in the Lists sheet (T001), not the name.
   - `class`: copy from the Lists sheet (e.g. `IT · Year 2 · Group A`).
   - `subject`: copy from the Lists sheet.
   - `room`: optional but helpful: students see it in their schedule.
3. **Double periods** (the same class and subject in two sessions in a row, e.g. morning 1 + morning 2):
   enter **two rows**. The system joins them automatically, and the teacher checks in **once**.
4. Collect the files and **Import** them (one file per faculty is fine). Every row is checked first.
   If any row is wrong, nothing is saved and the list of errors tells you the row and the reason.
   Tick *replace* only when you load the complete new semester timetable.

## Step 7 - Schedule check (before announcing)
**Timetable → Schedule check** lists everything that would make a schedule wrong:
- ❌ a teacher booked in two classes at the same time, or a class with two sessions at the same time
- ⚠️ teachers with no classes, classes with no sessions (forgotten rows?)
- ⚠️ scheduled teachers who have not joined Telegram (they will not get reminders)
- ⚠️ no semester in the calendar
- per class: how many students are on Telegram and how many have completed registration

Open any teacher (Teachers → name) or student (class → student) to see exactly the schedule they see in Telegram.
The search box at the top finds a teacher or student by name, ID, phone or parent phone.

## Step 8 - Let people verify their own schedule
- **Teachers**: send the invite links (Teachers → *Export invite links*). After joining, ask every teacher to open
  **🗓 My schedule** during the first week and tell the faculty head if something is wrong. Correct it in
  Timetable (or re-import). The change is visible in the bot immediately.
- **Students**: print the QR cards (Classes → class → *Print student QR cards*). After scanning, the bot asks for
  their registration (gender, date of birth, phone, parent/guardian, address, photo). They can skip steps and
  finish later with **📝 Complete registration**. Admins can also fill or correct everything on the student's page,
  or import the details from Excel. Existing students only get empty fields filled; nothing is overwritten.

## During the semester
- A teacher who changes a class: edit the Timetable (or re-import), then tell the teacher to check **🗓 My schedule**.
- Extra holiday: add it to the Academic Calendar. No reminders and no "missed" are generated that day.
- Each day the admins get the **Daily report** (Reports → Daily Report → *send automatically*): on time, late,
  missed, on leave and student attendance per class. Teachers more than 30 minutes late cannot check in
  (Settings → Rules → *Too late*); the head/admin are alerted and an admin can add a manual record with a reason.
