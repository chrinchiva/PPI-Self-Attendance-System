"""PPI dashboard (server-rendered). Run: uvicorn app.web.main:app --host 127.0.0.1 --port 8000"""
import io
import re
import json
import logging
import os
import secrets
import time as _time
import urllib.request
from contextlib import asynccontextmanager
from datetime import datetime, date, time, timedelta
from pathlib import Path
from fastapi import FastAPI, Depends, Request, Form, UploadFile, File
from fastapi.responses import RedirectResponse, Response, FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware
from ..config import config
from ..db import SessionLocal, init_db
from ..logging_setup import setup as setup_logging
from ..models import (Faculty, Teacher, ClassGroup, Subject, Student, Campus, SessionSlot, TimetableEntry, Holiday,
                      TeacherAttendance, AuditLog, User, StudentAttendance, SessionSurvey, LeaveRequest)
from ..seed import seed
from ..services import sessions as ss, settings as cfgs, studentatt as sa, leave as lv, schedule_io, backup, restore, student_self as ssf
from datetime import timezone
from ..version import VERSION
from .. import paths
from ..services import updates as upd, reports as rp, telegram_send as tgs, purge
from ..services import profiles as prof, schedule_view as sv, report_daily as rd, testmode, setup_guide as guide, teacher_io, rollover as ro, outreach as orc, subject_io, student_io, info_change as ic, seats, teacher_self
from ..models import CalendarEvent, InfoFix
from .i18n import NAV
from .security import hash_password, verify_password

log = logging.getLogger("ppi.web")
BASE = paths.resource("app", "web")
templates = Jinja2Templates(directory=str(BASE / "templates"))
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
templates.env.globals["SHIFTS"] = ss.SHIFTS
templates.env.globals["class_label"] = lambda c: f"{c.faculty.name_en} · Y{c.year} · {c.name}" + (f" ({c.term})" if c.term and not c.active else "")
YEARS = [1, 2, 3, 4, 5, 6]
templates.env.globals["APP_VERSION"] = VERSION
templates.env.globals["GENDERS"] = prof.GENDERS
templates.env.globals["DAYS"] = WEEKDAYS


def _logo_file():
    for ext in ("png", "jpg", "webp"):
        f = paths.BRAND_DIR / f"logo.{ext}"
        if f.exists():
            return f
    return None


templates.env.globals["logo_url"] = lambda: "/brand/logo?v=%d" % (int(_logo_file().stat().st_mtime) if _logo_file() else 0)
NAV["en"].update(sattend="Student Attendance", leave="Leave Requests", map="Map", calendar="Academic Calendar",
                 daily="Daily Report", verify="Verify Info", news="News & Events")
NAV["km"].update(sattend="វត្តមានសិស្ស", leave="សំណើច្បាប់", map="ផែនទី", calendar="ប្រតិទិនសិក្សា", daily="របាយការណ៍ប្រចាំថ្ងៃ",
                 verify="ផ្ទៀងផ្ទាត់ព័ត៌មាន", news="ព័ត៌មាន និងព្រឹត្តិការណ៍")


@asynccontextmanager
async def lifespan(app):
    setup_logging("web")
    init_db()
    with SessionLocal() as db:
        seed(db)
        if not db.scalar(select(User).limit(1)):
            db.add(User(username=config.admin_user, password_hash=hash_password(config.admin_password), role="superadmin"))
            db.commit()
    log.info("Web started")
    yield


app = FastAPI(title="PPI Attendance", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=config.secret_key, max_age=60 * 60 * 8, same_site="lax")  # 8h timeout
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


@app.middleware("http")
async def hardening(request: Request, call_next):
    """Basic CSRF defence (cross-site POST blocked) + security headers + never crash with a raw traceback."""
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
            return HTMLResponse("Blocked (cross-site request)", status_code=403)
    try:
        resp = await call_next(request)
    except Exception:
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return HTMLResponse("<h2>Something went wrong.</h2><p>The error was logged (data/logs/web.log). "
                            "<a href='/'>Back to dashboard</a></p>", status_code=500)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return resp


class LoginRequired(Exception):
    pass


@app.exception_handler(LoginRequired)
async def _login_redirect(request, exc):
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(404)
async def _nf(request, exc):
    return HTMLResponse("<h2>Not found</h2><a href='/'>Back to dashboard</a>", status_code=404)


def get_db():
    with SessionLocal() as db:
        yield db


def need_user(request: Request, db: Session = Depends(get_db)) -> User:
    uid = request.session.get("uid")
    u = db.get(User, uid) if uid else None
    if not u or not u.active:
        raise LoginRequired()
    return u


def bot_status(db: Session) -> dict:
    """Bot writes a heartbeat every 20 s; offline if silent for > 75 s."""
    raw = cfgs.get_text(db, "bot_heartbeat", "")
    age = None
    if raw:
        try:
            age = int((datetime.now(timezone.utc) - datetime.fromisoformat(raw)).total_seconds())
        except ValueError:
            age = None
    return {"online": age is not None and age < 75, "age": age, "username": cfgs.get_text(db, "bot_username", "")}


def alerts(db: Session) -> dict:
    return {"teachers": db.scalar(select(func.count()).select_from(Teacher).where(Teacher.status == "pending")) or 0,
            "leave": db.scalar(select(func.count()).select_from(LeaveRequest).where(LeaveRequest.status == "pending")) or 0}


def render(request: Request, name: str, user: User | None = None, db: Session | None = None, **ctx):
    lang = request.session.get("lang", "en")
    flash_ = request.session.pop("flash", None)
    al = alerts(db) if (db is not None and user) else {"teachers": 0, "leave": 0}
    bs = bot_status(db) if (db is not None and user) else {"online": False, "age": None, "username": ""}
    tm = testmode.info(db) if (db is not None and user) else {"on": False}
    gd = None
    if db is not None and user and not guide.is_done(db):
        st_ = guide.steps(db, user, bs["online"])
        gd = {"done": sum(s["done"] for s in st_), "total": len(st_)}
    return templates.TemplateResponse(request, name, {"user": user, "lang": lang, "nav": NAV[lang], "flash": flash_,
                                                      "alerts": al, "bot": bs, "weekdays": WEEKDAYS, "path": request.url.path,
                                                      "testmode": tm, "guide": gd, **ctx})


def flash(request: Request, msg: str, error: bool = False):
    request.session["flash"] = ("!" if error else "") + msg[:300]


def audit(db, user, action, entity, entity_id, detail=""):
    db.add(AuditLog(at=ss.now_local(), actor=f"web:{user.username}", action=action, entity=entity,
                    entity_id=entity_id, detail=detail[:1000]))


def notify_telegram(tg_id: int | None, text: str):
    """Best-effort message via Bot API (never breaks the web request)."""
    if not tg_id or not config.bot_token or "REPLACE_ME" in config.bot_token:
        return
    try:
        data = json.dumps({"chat_id": tg_id, "text": text}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{config.bot_token}/sendMessage", data=data,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:
        log.info("telegram notify failed: %s", e)


def go(url: str):
    return RedirectResponse(url, status_code=303)


def xlsx(data: bytes, name: str) -> Response:
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------- auth (with brute-force lock) ----------------
_fails: dict[str, list[float]] = {}


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/status")
def api_status(user: User = Depends(need_user), db: Session = Depends(get_db)):
    if upd.due(db):
        upd.background_check(SessionLocal)
    c = upd.cached(db)
    return {"bot": bot_status(db), "alerts": alerts(db),
            "update": {"newer": bool(c.get("newer")), "latest": c.get("latest", "")}}


@app.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@app.post("/login")
def login(request: Request, username: str = Form(), password: str = Form(), db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    recent = [t for t in _fails.get(ip, []) if _time.time() - t < 300]
    if len(recent) >= 5:
        flash(request, "Too many attempts. Wait 5 minutes.", True)
        return go("/login")
    u = db.scalar(select(User).where(User.username == username))
    if u and u.active and verify_password(password, u.password_hash):
        _fails.pop(ip, None)
        request.session["uid"] = u.id
        return go("/")
    _fails[ip] = recent + [_time.time()]
    flash(request, "Wrong username or password", True)
    return go("/login")


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return go("/login")


@app.get("/lang/{code}")
def set_lang(request: Request, code: str):
    request.session["lang"] = "km" if code == "km" else "en"
    return go(request.headers.get("referer") or "/")


@app.post("/password")
def change_password(request: Request, old: str = Form(), new: str = Form(),
                    user: User = Depends(need_user), db: Session = Depends(get_db)):
    if not verify_password(old, user.password_hash) or len(new) < 8:
        flash(request, "Wrong current password, or new password shorter than 8 characters", True)
    else:
        user.password_hash = hash_password(new)
        audit(db, user, "change_password", "user", user.id)
        db.commit()
        flash(request, "Password changed")
    return go("/settings#security")


# ---------------- dashboard ----------------
def dashboard_data(db: Session) -> dict:
    now = ss.now_local()
    today = now.date()
    rules = cfgs.get_rules(db)
    slots = {s.id: s for s in db.scalars(select(SessionSlot))}
    teachers = {t.id: t for t in db.scalars(select(Teacher))}
    classes = {c.id: c for c in db.scalars(select(ClassGroup))}
    recs = list(db.scalars(select(TeacherAttendance).where(TeacherAttendance.day == today).order_by(TeacherAttendance.start_time.desc())))
    have = {(r.teacher_id, sid) for r in recs for sid in ss.covered_slot_ids(db, r)}  # double periods cover 2 slots
    sched = list(db.scalars(select(TimetableEntry).where(TimetableEntry.weekday == today.weekday())))
    holiday = ss.is_holiday(db, today)
    on_leave_ids = lv.on_leave_ids(db, today)
    missing = []
    for e in sched:
        s = slots[e.slot_id]
        st, en = ss.slot_bounds(s, today)
        if holiday or e.teacher_id in on_leave_ids or (e.teacher_id, e.slot_id) in have \
                or ss.is_holiday(db, today, teachers[e.teacher_id].faculty_id):
            continue
        if st + timedelta(minutes=rules.late_after_min) <= now < en + timedelta(minutes=60):
            missing.append({"teacher": teachers[e.teacher_id], "slot": s, "class": classes.get(e.class_id)})
    cards = []
    for f in db.scalars(select(Faculty).order_by(Faculty.id)):
        ids = {t.id for t in teachers.values() if t.faculty_id == f.id}
        fr = [r for r in recs if r.teacher_id in ids]
        cards.append({"f": f, "teachers": len(ids), "scheduled": sum(1 for e in sched if e.teacher_id in ids),
                      "in": len(fr), "open": sum(1 for r in fr if r.status == "open"), "late": sum(1 for r in fr if r.is_late),
                      "missing": sum(1 for m in missing if m["teacher"].id in ids), "leave": len(ids & on_leave_ids)})
    rows = [{"r": r, "t": teachers[r.teacher_id], "slot": slots[r.slot_id], "cls": classes.get(r.class_id),
             "new": (now - r.start_time) < timedelta(minutes=2)} for r in recs]
    return dict(now=now, cards=cards, rows=rows, missing=missing, holiday=holiday, bot=bot_status(db),
                on_leave=[teachers[i] for i in on_leave_ids if i in teachers],
                totals={"in": len(recs), "open": sum(r.status == "open" for r in recs), "late": sum(r.is_late for r in recs),
                        "missing": len(missing), "leave": len(on_leave_ids)})


@app.get("/")
def dashboard(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    if not guide.is_done(db) and not request.session.get("guide_seen"):  # first launch: open the setup guide once per login
        request.session["guide_seen"] = 1
        return go("/setup")
    d = dashboard_data(db)
    d["pending"] = alerts(db)["teachers"]
    return render(request, "dashboard.html", user, db, **d)


@app.get("/live/dashboard")
def dashboard_live(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    return render(request, "_live.html", user, db, **dashboard_data(db))


# ---------------- teachers ----------------
def bot_username(db) -> str:
    return cfgs.get_text(db, "bot_username", "")


@app.get("/teachers")
def teachers(request: Request, faculty: int = 0, status: str = "", user: User = Depends(need_user),
             db: Session = Depends(get_db)):
    q = select(Teacher).order_by(Teacher.teacher_code)
    if faculty:
        q = q.where(Teacher.faculty_id == faculty)
    if status:
        q = q.where(Teacher.status == status)
    return render(request, "teachers.html", user, db, rows=db.scalars(q).all(), faculties=db.scalars(select(Faculty)).all(),
                  f=faculty, st=status, bot_username=bot_username(db))


@app.get("/teachers/invites.xlsx")
def invites_xlsx(user: User = Depends(need_user), db: Session = Depends(get_db)):
    """Preset teachers join by tapping their personal link; the link is single-use."""
    from openpyxl import Workbook
    bu = bot_username(db)
    wb = Workbook()
    ws = wb.active
    ws.append(["teacher_code", "name", "faculty", "telegram_invite_link"])
    for t in db.scalars(select(Teacher).where(Teacher.telegram_id.is_(None)).order_by(Teacher.teacher_code)):
        if not t.invite_token:
            t.invite_token = secrets.token_urlsafe(9)
        ws.append([t.teacher_code, t.name, t.faculty.name_en, f"https://t.me/{bu}?start={t.invite_token}" if bu else "(start the bot once)"])
    db.commit()
    for col, w in zip("ABCD", (14, 28, 22, 60)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return xlsx(buf.getvalue(), "teacher_invite_links.xlsx")


@app.get("/teachers/template.xlsx")
def teachers_template(data: int = 0, user: User = Depends(need_user), db: Session = Depends(get_db)):
    """Blank import template, or (data=1) every teacher with all details - edit and re-import to update."""
    return xlsx(teacher_io.template(db, bool(data)), "teachers.xlsx" if data else "teachers_import_template.xlsx")


@app.post("/teachers/import")
async def teachers_import(request: Request, file: UploadFile = File(), create_faculties: str = Form(""),
                          user: User = Depends(need_user), db: Session = Depends(get_db)):
    try:
        res = teacher_io.import_workbook(db, await file.read(), create_faculties=bool(create_faculties))
    except Exception as e:
        log.exception("teacher import failed")
        res = {"ok": False, "errors": [f"Could not read the file: {e.__class__.__name__}. Use the .xlsx template."], "added": 0}
    audit(db, user, "import", "teacher", None, f"ok={res['ok']} added={res.get('added')} updated={res.get('updated')}")
    db.commit()
    return render(request, "import_result.html", user, db, res=res, what="Teacher import", back="/teachers")


@app.post("/teachers/add")
def teacher_add(request: Request, teacher_code: str = Form(), name: str = Form(), faculty_id: int = Form(),
                phone: str = Form(""), user: User = Depends(need_user), db: Session = Depends(get_db)):
    code = teacher_code.strip()
    if not code or db.scalar(select(Teacher).where(Teacher.teacher_code == code)):
        flash(request, "Teacher ID is empty or already exists", True)
    else:
        t = Teacher(teacher_code=code, name=name.strip(), faculty_id=faculty_id, phone=phone or None,
                    invite_token=secrets.token_urlsafe(9))
        db.add(t)
        db.flush()
        audit(db, user, "create", "teacher", t.id, t.name)
        db.commit()
        flash(request, "Teacher added - copy the invite link from the list")
    return go("/teachers")


@app.get("/teachers/{tid}")
def teacher_edit_page(request: Request, tid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    t = db.get(Teacher, tid)
    if not t:
        return go("/teachers")
    recent = db.scalars(select(TeacherAttendance).where(TeacherAttendance.teacher_id == tid)
                        .order_by(TeacherAttendance.day.desc(), TeacherAttendance.start_time.desc()).limit(15)).all()
    n = db.scalar(select(func.count()).select_from(TeacherAttendance).where(TeacherAttendance.teacher_id == tid)) or 0
    n_late = db.scalar(select(func.count()).select_from(TeacherAttendance).where(TeacherAttendance.teacher_id == tid,
                                                                                TeacherAttendance.is_late == True)) or 0  # noqa: E712
    return render(request, "teacher_edit.html", user, db, t=t, faculties=db.scalars(select(Faculty)).all(),
                  week=sv.teacher_week(db, tid), recent=recent, n=n, n_late=n_late, fp=teacher_self.fingerprint(db, t),
                  edit_open=teacher_self.is_open(db))


@app.post("/teachers/{tid}")
def teacher_edit(request: Request, tid: int, name: str = Form(), faculty_id: int = Form(), phone: str = Form(""),
                 role: str = Form("teacher"), lang: str = Form("km"), teacher_code: str = Form(""),
                 gender: str = Form(""), dob: str = Form(""), email: str = Form(""), address: str = Form(""),
                 position: str = Form(""), degree: str = Form(""), specialty: str = Form(""), hire_date: str = Form(""),
                 note: str = Form(""), name_km: str = Form(""), user: User = Depends(need_user), db: Session = Depends(get_db)):
    t = db.get(Teacher, tid)
    if not t:
        return go("/teachers")
    code = teacher_code.strip() or t.teacher_code
    if db.scalar(select(Teacher).where(Teacher.teacher_code == code, Teacher.id != tid)):
        flash(request, f"Teacher ID {code} is already used by another teacher", True)
        return go(f"/teachers/{tid}")
    t.teacher_code = code
    t.name, t.faculty_id, t.phone, t.lang = name, faculty_id, phone or None, ("en" if lang == "en" else "km")
    t.role = role if role in ("teacher", "head", "admin") else "teacher"
    t.gender, t.dob, t.hire_date = prof.gender(gender), prof.parse_day(dob), prof.parse_day(hire_date)
    t.email, t.address, t.position = email.strip() or None, address.strip() or None, position.strip() or None
    t.degree, t.specialty, t.note = degree.strip() or None, specialty.strip() or None, note.strip() or None
    t.name_km = name_km.strip() or None
    audit(db, user, "update", "teacher", tid, f"{name} role={t.role}")
    db.commit()
    flash(request, "Saved")
    return go(f"/teachers/{tid}")


# ---------------- photos (teachers + students) ----------------
@app.get("/photos/{name}")
def photo(name: str, user: User = Depends(need_user)):
    f = prof.photo_file(name)
    if not f:
        return HTMLResponse("Not found", status_code=404)
    return Response(f.read_bytes(), media_type=prof.MEDIA[f.suffix[1:]], headers={"Cache-Control": "private, max-age=86400"})


async def _upload_photo(request: Request, db: Session, user: User, obj, kind: str) -> None:
    form = await request.form()
    up = form.get("file")
    data = await up.read() if up is not None and hasattr(up, "read") else b""
    if form.get("remove"):
        prof.delete_photo(obj.photo)
        obj.photo = None
        msg = "Photo removed"
    else:
        try:
            obj.photo = prof.save_photo(kind, obj.id, data, obj.photo)
        except ValueError as e:
            flash(request, str(e), True)
            return
        msg = "Photo saved"
    audit(db, user, "photo", kind, obj.id, msg)
    db.commit()
    flash(request, msg)


@app.post("/teachers/{tid}/photo")
async def teacher_photo(request: Request, tid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    t = db.get(Teacher, tid)
    if t:
        await _upload_photo(request, db, user, t, "teacher")
    return go(f"/teachers/{tid}")


@app.post("/students/{sid}/photo")
async def student_photo(request: Request, sid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    st = db.get(Student, sid)
    if st:
        await _upload_photo(request, db, user, st, "student")
    return go(f"/students/{sid}")


@app.post("/teachers/{tid}/status")
def teacher_status(request: Request, tid: int, action: str = Form(), user: User = Depends(need_user),
                   db: Session = Depends(get_db)):
    t = db.get(Teacher, tid)
    if action == "approve":
        t.status = "approved"
        notify_telegram(t.telegram_id, "✅ Your account is approved. Send /start. / គណនីរបស់អ្នកត្រូវបានអនុម័ត។ សូមផ្ញើ /start")
    elif action == "block":
        t.status = "blocked"
    elif action == "unlink":  # allow re-registration on a new Telegram account
        t.telegram_id, t.status, t.invite_token = None, "unlinked", secrets.token_urlsafe(9)
    elif action == "invite":
        t.invite_token = secrets.token_urlsafe(9)
    audit(db, user, action, "teacher", tid, t.name)
    db.commit()
    flash(request, f"{t.name}: {action} done")
    return go(request.headers.get("referer") or "/teachers")


# ---------------- classes & students ----------------
@app.get("/classes")
def classes_page(request: Request, faculty: int = 0, year: int = 0, shift: str = "", archived: int = 0,
                 user: User = Depends(need_user), db: Session = Depends(get_db)):
    counts = ro.active_counts(db)
    q = select(ClassGroup).where(ClassGroup.active.is_(not archived)).order_by(ClassGroup.faculty_id, ClassGroup.year, ClassGroup.name)
    if faculty:
        q = q.where(ClassGroup.faculty_id == faculty)
    if year:
        q = q.where(ClassGroup.year == year)
    if shift:
        q = q.where(ClassGroup.shift == shift)
    rows = [{"c": c, "n": counts.get(c.id, 0)} for c in db.scalars(q)]
    n_arch = db.scalar(select(func.count()).select_from(ClassGroup).where(ClassGroup.active.is_(False))) or 0
    return render(request, "classes.html", user, db, rows=rows, faculties=db.scalars(select(Faculty)).all(),
                  years=YEARS, f=faculty, y=year, sh=shift, archived=archived, n_arch=n_arch)


@app.get("/classes/students-template.xlsx")
def students_template(data: int = 0, user: User = Depends(need_user), db: Session = Depends(get_db)):
    """One sheet per active class; data=1 also lists the students already there."""
    return xlsx(student_io.workbook(db, bool(data)), "students_all_classes.xlsx")


@app.post("/classes/students-import")
async def students_import_all(request: Request, file: UploadFile = File(), user: User = Depends(need_user),
                              db: Session = Depends(get_db)):
    res = student_io.import_workbook(db, await file.read())
    audit(db, user, "import", "student", None, f"all classes ok={res['ok']} added={res.get('added')} updated={res.get('updated')}")
    db.commit()
    return render(request, "import_result.html", user, db, res=res, what="Student import (all classes)", back="/classes")


@app.post("/classes/add")
def class_add(request: Request, name: str = Form(), faculty_id: int = Form(), year: int = Form(1),
              shift: str = Form("morning"), user: User = Depends(need_user), db: Session = Depends(get_db)):
    c = ClassGroup(name=name.strip(), faculty_id=faculty_id, year=max(1, min(year, 6)), shift=shift)
    db.add(c)
    db.flush()
    audit(db, user, "create", "class", c.id, f"{name} year {c.year}")
    db.commit()
    return go(f"/classes?faculty={faculty_id}&year={c.year}")


@app.post("/classes/{cid}/update")
def class_update(request: Request, cid: int, name: str = Form(), year: int = Form(), shift: str = Form(),
                 faculty_id: int = Form(0), user: User = Depends(need_user), db: Session = Depends(get_db)):
    c = db.get(ClassGroup, cid)
    if not c:
        return go("/classes")
    c.name, c.year, c.shift = name.strip(), max(1, min(year, 6)), shift
    if faculty_id and db.get(Faculty, faculty_id):
        c.faculty_id = faculty_id
    audit(db, user, "update", "class", cid, f"{name} year {c.year}")
    db.commit()
    flash(request, "Class saved")
    return go(f"/classes/{cid}")


@app.get("/classes/{cid}")
def class_detail(request: Request, cid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    c = db.get(ClassGroup, cid)
    if not c:
        return go("/classes")
    st = db.scalars(select(Student).where(Student.class_id == cid).order_by(Student.status != "active", Student.student_code)).all()
    return render(request, "class_detail.html", user, db, c=c, students=st, pct=sa.student_percentages(db, cid),
                  years=YEARS, bot_username=bot_username(db), faculties=db.scalars(select(Faculty)).all(),
                  targets=[k for k in ro.active_classes(db) if k.id != cid], class_label=ro.label)


@app.post("/classes/{cid}/students/bulk")
async def students_bulk(request: Request, cid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    """Selected students: mark dropped / graduated / active, or move them to another class."""
    form = await request.form()
    ids = [int(v) for v in form.getlist("sid") if str(v).isdigit()]
    action = str(form.get("action") or "")
    if action in ("lock", "unlock"):  # sample students are verified on their own page, after a look at the data
        done = [i for i in ids if (st := db.get(Student, i)) and st.class_id == cid and not st.seat
                and (seats.verify if action == "lock" else seats.unlock)(db, st)]
        audit(db, user, "update", "student", None, f"{action} class={cid} ids={done[:50]}")
        db.commit()
        flash(request, f"{len(done)} student(s) " + ("verified and locked" if action == "lock" else "unlocked"), not done)
        return go(f"/classes/{cid}")
    res = ro.bulk(db, ids, action)
    if not res["ok"]:
        flash(request, res["error"], True)
    else:
        audit(db, user, "update", "student", None, f"bulk {action} class={cid} ids={ids[:50]} changed={res['changed']}")
        db.commit()
        flash(request, f"{res['changed']} student(s) updated")
    return go(f"/classes/{cid}")


def _qr_svg(url: str, scale: int = 5) -> str:
    import segno
    return segno.make(url, error="m").svg_inline(scale=scale, border=2, dark="#0f172a")


@app.get("/classes/{cid}/qr")
def class_qr_cards(request: Request, cid: int, linked: int = 0, user: User = Depends(need_user), db: Session = Depends(get_db)):
    """Printable A4 sheet of student QR cards. Scanning opens the bot and links the student's Telegram."""
    c = db.get(ClassGroup, cid)
    bu = bot_username(db)
    cards = []
    for st in db.scalars(select(Student).where(Student.class_id == cid, Student.status == "active").order_by(Student.student_code)):
        if st.telegram_id and not linked:
            continue
        if not st.invite_token and not st.telegram_id:
            st.invite_token = ssf.new_token()
        url = ssf.qr_url(bu, st)
        cards.append({"s": st, "svg": _qr_svg(url) if url else None})
    db.commit()
    return render(request, "qr_cards.html", user, db, c=c, cards=cards, bu=bu, linked=linked)


# ---------------- sample students: QR cards that real students fill in ----------------
@app.get("/samples")
def samples_page(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    return render(request, "samples.html", user, db, rows=seats.overview(db), waiting=seats.waiting(db), filling=seats.filling(db),
                  class_label=ro.label, fp=seats.fingerprint, miss=seats.missing, sample_code=seats.sample_code,
                  max_n=seats.MAX_PER_CLASS)


@app.post("/samples/create")
async def samples_create(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    form = await request.form()
    want = {int(k[2:]): int(v) for k, v in form.items() if k.startswith("n_") and k[2:].isdigit() and str(v).isdigit() and int(v)}
    made = {cid: seats.create(db, cid, n) for cid, n in want.items()}
    total = sum(made.values())
    if total:
        audit(db, user, "create", "student", None, f"sample cards {', '.join(f'class={c}:{n}' for c, n in made.items())}"[:400])
        db.commit()
    short = sum(want.values()) - total
    flash(request, (f"{total} sample student(s) created in {sum(1 for n in made.values() if n)} class(es). Now print the QR cards." if total
                    else "Nothing created: enter a number for at least one class.")
          + (f" {short} not created: a class can have at most {seats.MAX_PER_CLASS} free cards." if short else ""), not total)
    return go(_safe_back(str(form.get("back") or "/samples"), "/samples"))


@app.post("/samples/{cid}/delete-free")
def samples_delete_free(request: Request, cid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    n = seats.delete_free(db, cid)
    audit(db, user, "delete", "student", None, f"class={cid} {n} unused sample cards")
    db.commit()
    flash(request, f"{n} unused card(s) deleted")
    return go("/samples")


@app.post("/samples/verify")
async def samples_verify(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    done, changed = [], 0
    for v in (await request.form()).getlist("pick"):
        sid, _, fp = str(v).partition(":")
        st = db.get(Student, int(sid)) if sid.isdigit() else None
        if st is None or not st.seat:
            continue
        if seats.fingerprint(st) != fp or not seats.verify(db, st):
            changed += 1
        else:
            done.append(st.id)
    if done:
        audit(db, user, "update", "student", None, f"verified sample students {done[:50]}")
        db.commit()
    flash(request, f"{len(done)} student(s) verified and locked"
          + (f" · {changed} changed their information while you were looking: check them again" if changed else ""), not done)
    return go("/samples")


@app.post("/students/{sid}/lock")
def student_lock(request: Request, sid: int, fp: str = Form(""), unlock: str = Form(""), user: User = Depends(need_user),
                 db: Session = Depends(get_db)):
    """Admin verifies one student (only admins can change the data afterwards), or lets the student edit again."""
    st = db.get(Student, sid)
    if not st:
        return go("/classes")
    if unlock:
        ok, msg = seats.unlock(db, st), "Unlocked: the student can correct their information again"
    elif seats.fingerprint(st) != fp:
        ok, msg = False, ""
    else:
        ok, msg = seats.verify(db, st), "Verified and locked: only admins can change this student now"
    if ok:
        audit(db, user, "update", "student", sid, "unlock" if unlock else "verified and locked")
        db.commit()
    flash(request, msg if ok else "Not done: the information changed meanwhile, or the name is still a sample name. Check it again.", not ok)
    return go(f"/students/{sid}")


@app.post("/samples/{sid}/back")
def samples_back(request: Request, sid: int, reason: str = Form(""), user: User = Depends(need_user), db: Session = Depends(get_db)):
    st = db.get(Student, sid)
    ok = bool(st) and seats.send_back(db, st, reason)
    if ok:
        audit(db, user, "update", "student", sid, "sample sent back")
        db.commit()
    flash(request, "Sent back - the student is told in Telegram" if ok else "This student is no longer waiting", not ok)
    return go("/samples")


@app.post("/samples/{sid}/clear")
def samples_clear(request: Request, sid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    st = db.get(Student, sid)
    who = f"{st.student_code} {st.name}" if st else ""
    new = seats.clear(db, st) if st else None
    if new:
        audit(db, user, "delete", "student", sid, f"sample card cleared: {who}")
        db.commit()
    flash(request, f"Card {new.seat_no} is free again. Print its new QR." if new else "Already verified: use Delete student instead", not new)
    return go("/samples")


@app.get("/students/{sid}/qr.svg")
def student_qr_svg(sid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    st = db.get(Student, sid)
    url = ssf.qr_url(bot_username(db), st) if st else None
    if not url:
        return HTMLResponse("No QR (student already linked, or bot has not started yet)", status_code=404)
    import segno, io as _io
    buf = _io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=8, border=2)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.post("/students/{sid}/qr/reset")
def student_qr_reset(request: Request, sid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    st = db.get(Student, sid)
    ssf.reset_qr(db, st)
    audit(db, user, "reset_qr", "student", sid, st.name)
    db.commit()
    flash(request, f"{st.name}: Telegram unlinked, new QR ready")
    return go(f"/classes/{st.class_id}")


@app.post("/classes/{cid}/students/add")
def student_add(request: Request, cid: int, student_code: str = Form(), name: str = Form(), phone: str = Form(""),
                user: User = Depends(need_user), db: Session = Depends(get_db)):
    if not student_code.strip() or db.scalar(select(Student).where(Student.student_code == student_code.strip())):
        flash(request, "Student ID empty or already exists", True)
    else:
        db.add(Student(student_code=student_code.strip(), name=name.strip(), class_id=cid, phone=phone or None,
                       invite_token=ssf.new_token()))
        db.commit()
    return go(f"/classes/{cid}")


@app.post("/classes/{cid}/students/import")
async def student_import(request: Request, cid: int, file: UploadFile = File(), user: User = Depends(need_user),
                         db: Session = Depends(get_db)):
    """Excel (.xlsx): student_code, name, [phone, gender, date_of_birth, parent_name, parent_phone, address, email].
    First row = header. Existing students (same ID) get their empty fields filled in, nothing is overwritten."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(await file.read()), read_only=True)
    except Exception:
        flash(request, "Could not read this file. Use an .xlsx Excel file.", True)
        return go(f"/classes/{cid}")
    added = skipped = updated = 0
    cell = lambda row, i: (str(row[i]).strip() if len(row) > i and row[i] is not None and str(row[i]).strip() else None)
    for i, row in enumerate(wb.active.iter_rows(values_only=True)):
        if i == 0 or not row or not row[0] or not row[1]:
            continue
        code = str(row[0]).strip()
        vals = {"phone": cell(row, 2), "gender": prof.gender(cell(row, 3)),
                "dob": prof.parse_day(row[4] if len(row) > 4 else None), "parent_name": cell(row, 5),
                "parent_phone": cell(row, 6), "address": cell(row, 7), "email": cell(row, 8)}
        old = db.scalar(select(Student).where(Student.student_code == code))
        if old:
            filled = [k for k, v in vals.items() if v and not getattr(old, k)]
            for k in filled:
                setattr(old, k, vals[k])
            updated += bool(filled)
            skipped += not filled
            continue
        db.add(Student(student_code=code, name=str(row[1]).strip(), class_id=cid, invite_token=ssf.new_token(), **vals))
        added += 1
    audit(db, user, "import", "student", None, f"class={cid} added={added} updated={updated} skipped={skipped}")
    db.commit()
    flash(request, f"Imported {added} new students, filled in details for {updated}, {skipped} unchanged")
    return go(f"/classes/{cid}")


# ---------------- new academic year / semester ----------------
@app.get("/rollover")
def rollover_page(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    old_t, new_t = ro.default_term()
    return render(request, "rollover.html", user, db, rows=ro.overview(db), old_t=old_t, new_t=new_t, res=None, pres=None)


@app.post("/rollover/new-year")
async def rollover_new_year(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    form = await request.form()
    acts = {int(k[4:]): str(v) for k, v in form.items() if k.startswith("act_") and k[4:].isdigit()}
    if str(form.get("confirm") or "") != "1":
        flash(request, "Tick the confirmation box first", True)
        return go("/rollover")
    path = backup.backup_now()  # safety net: everything can be restored from this zip
    res = ro.new_year(db, acts, str(form.get("old_term") or ""), str(form.get("new_term") or ""))
    if res["ok"]:
        audit(db, user, "update", "class", None, f"new year: promoted={res['promoted']} graduated={res['graduated_classes']} "
              f"archived={res['archived']} moved={res['students_moved']} backup={path and os.path.basename(path)}")
        db.commit()
    old_t, new_t = ro.default_term()
    return render(request, "rollover.html", user, db, rows=ro.overview(db), old_t=old_t, new_t=new_t, res=res, pres=None,
                  backup_file=path and os.path.basename(path))


@app.get("/rollover/placement.xlsx")
def rollover_placement(user: User = Depends(need_user), db: Session = Depends(get_db)):
    return xlsx(ro.placement_workbook(db), f"student_placement_{ss.now_local():%Y%m%d}.xlsx")


@app.post("/rollover/placement")
async def rollover_placement_import(request: Request, file: UploadFile = File(), user: User = Depends(need_user),
                                    db: Session = Depends(get_db)):
    path = backup.backup_now()
    pres = ro.import_placement(db, await file.read())
    if pres["ok"]:
        audit(db, user, "import", "student", None, f"placement moved={pres['moved']} dropped={pres['dropped']} "
              f"graduated={pres['graduated']} reactivated={pres['reactivated']}")
        db.commit()
    old_t, new_t = ro.default_term()
    return render(request, "rollover.html", user, db, rows=ro.overview(db), old_t=old_t, new_t=new_t, res=None, pres=pres,
                  backup_file=path and os.path.basename(path))


# ---------------- verify information / news & events (sent through the bot) ----------------
def _safe_back(back: str, default: str) -> str:
    return back if back.startswith("/") and not back.startswith("//") else default


@app.get("/verify")
def verify_page(request: Request, status: str = "open", user: User = Depends(need_user), db: Session = Depends(get_db)):
    return render(request, "verify.html", user, db, st=orc.verify_stats(db), fixes=orc.fixes(db, status), status=status,
                  faculties=db.scalars(select(Faculty)).all(), classes=ro.active_classes(db), out=orc.outbox_counts(db),
                  bot=bot_status(db))


@app.get("/verify/teachers")
def verify_teachers_page(request: Request, faculty: int = 0, user: User = Depends(need_user), db: Session = Depends(get_db)):
    rows = []
    for t in teacher_self.to_verify(db, faculty):
        lines = [f"{sv.DAYS_EN[wd]} {r['time']} · {r['class'].name if r['class'] else '?'} · {r['subject'].name if r['subject'] else '?'}"
                 for wd, day in enumerate(sv.teacher_week(db, t.id)) for r in day]
        rows.append({"t": t, "fp": teacher_self.fingerprint(db, t), "lines": lines})
    return render(request, "verify_teachers.html", user, db, rows=rows, open=teacher_self.is_open(db), f=faculty,
                  faculties=db.scalars(select(Faculty)).all())


@app.post("/verify/teachers/switch")
def verify_teachers_switch(request: Request, open: str = Form(""), tell: str = Form(""), user: User = Depends(need_user),
                           db: Session = Depends(get_db)):
    n = teacher_self.set_open(db, bool(open), bool(tell))
    audit(db, user, "update", "settings", None, f"teacher_edit={'open' if open else 'closed'} told={n}")
    db.commit()
    flash(request, ("Teachers can edit now" + (f" - {n} told on Telegram" if tell else "")) if open else
          "Closed: teachers can no longer change their information or classes")
    return go("/verify/teachers")


@app.post("/verify/teachers/verify")
async def verify_teachers_verify(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    form = await request.form()
    done, changed = [], 0
    for v in form.getlist("pick"):
        tid, _, fp = str(v).partition(":")
        t = db.get(Teacher, int(tid)) if tid.isdigit() else None
        if t is None or t.admin_locked:
            continue
        if teacher_self.fingerprint(db, t) != fp:
            changed += 1
        elif teacher_self.verify(db, t):
            done.append(t.id)
    if done:
        audit(db, user, "update", "teacher", None, f"verified and locked {done[:100]}")
        db.commit()
    flash(request, f"{len(done)} teacher(s) verified and locked"
          + (f" · {changed} changed something while you were looking: check them again" if changed else ""), not done)
    f = str(form.get("faculty") or "0")
    return go(f"/verify/teachers?faculty={f if f.isdigit() else 0}")


@app.post("/teachers/{tid}/lock")
def teacher_lock(request: Request, tid: int, fp: str = Form(""), unlock: str = Form(""), user: User = Depends(need_user),
                 db: Session = Depends(get_db)):
    t = db.get(Teacher, tid)
    if not t:
        return go("/teachers")
    if unlock:
        ok, msg = teacher_self.unlock(db, t), "Unlocked" + ("" if teacher_self.is_open(db) else
                                                            ". Editing is still closed for all teachers: open it under Verify Info → Teachers")
    else:
        ok, msg = teacher_self.fingerprint(db, t) == fp and teacher_self.verify(db, t), "Verified and locked: only admins can change this teacher now"
    if ok:
        audit(db, user, "update", "teacher", tid, "unlock" if unlock else "verified and locked")
        db.commit()
    flash(request, msg if ok else "Not done: something changed meanwhile. Check it again.", not ok)
    return go(f"/teachers/{tid}")


@app.post("/verify/ask")
def verify_ask(request: Request, who: str = Form(), all_again: str = Form(""), back: str = Form("/verify"),
               user: User = Depends(need_user), db: Session = Depends(get_db)):
    people = orc.verify_targets(db, who, only_unverified=not all_again)
    n = orc.ask_verify(db, people)
    audit(db, user, "update", "verify", None, f"ask {who} -> {n}")
    db.commit()
    flash(request, f"Verification queued for {n} person(s) - the bot sends it within a few seconds" if n else
          "Nobody to ask (not linked to Telegram, or already verified)", not n)
    return go(_safe_back(back, "/verify"))


@app.post("/verify/fix/{fid}/done")
def verify_fix_done(request: Request, fid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    fx = db.get(InfoFix, fid)
    if fx and fx.status == "open" and not ic.changes(fx):  # a proposed value must be approved or rejected instead
        fx.status, fx.done_by, fx.done_at = "done", user.username, ss.now_local()
        audit(db, user, "update", "info_fix", fid, "done")
        db.commit()
    return go("/verify")


@app.post("/verify/fix/{fid}/approve")
def verify_fix_approve(request: Request, fid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    fx = db.get(InfoFix, fid)
    if fx and ic.approve(db, fx, user.username):
        audit(db, user, "update", "info_fix", fid, f"approved student={fx.person_id} {', '.join(ic.changes(fx))}")
        db.commit()
        flash(request, "Change approved and saved - the student is told in Telegram")
    else:
        flash(request, "This request is no longer open (already handled, or the student sent a newer one)", True)
    return go("/verify")


@app.post("/verify/fix/{fid}/reject")
def verify_fix_reject(request: Request, fid: int, reason: str = Form(""), user: User = Depends(need_user),
                      db: Session = Depends(get_db)):
    fx = db.get(InfoFix, fid)
    if fx and ic.reject(db, fx, user.username, reason):
        audit(db, user, "update", "info_fix", fid, f"rejected student={fx.person_id} {', '.join(ic.changes(fx))}")
        db.commit()
        flash(request, "Request rejected - nothing was changed")
    else:
        flash(request, "This request is no longer open (already handled, or the student sent a newer one)", True)
    return go("/verify")


@app.get("/news")
def news_page(request: Request, title: str = "", day: str = "", body: str = "", user: User = Depends(need_user),
              db: Session = Depends(get_db)):
    return render(request, "news.html", user, db, rows=orc.announcement_rows(db), faculties=db.scalars(select(Faculty)).all(),
                  classes=ro.active_classes(db), pre={"title": title, "day": day, "body": body}, out=orc.outbox_counts(db),
                  bot=bot_status(db))


@app.post("/news")
def news_send(request: Request, title: str = Form(), body: str = Form(""), audience: str = Form("all"),
              event_day: str = Form(""), add_calendar: str = Form(""), user: User = Depends(need_user),
              db: Session = Depends(get_db)):
    if not title.strip():
        flash(request, "Title is required", True)
        return go("/news")
    day = prof.parse_day(event_day)
    a = orc.announce(db, title, body, audience, day, by=user.username)
    if add_calendar and day:
        db.add(CalendarEvent(name=title.strip()[:120], kind="event", start=day, end=day, note=(body or "").strip()[:250] or None,
                             faculty_id=int(audience.split(":")[1]) if audience.startswith(("faculty:", "tfaculty:")) else None))
    audit(db, user, "create", "announcement", a.id, f"{a.title} -> {a.audience} ({a.recipients})")
    db.commit()
    flash(request, f"Announcement queued for {a.recipients} people" if a.recipients else
          "Saved, but nobody in this group has linked Telegram yet", not a.recipients)
    return go("/news")


# ---------------- subjects ----------------
@app.get("/subjects")
def subjects_page(request: Request, faculty: int = 0, year: int = -1, q: str = "", user: User = Depends(need_user),
                  db: Session = Depends(get_db)):
    sel = select(Subject).order_by(Subject.faculty_id, Subject.year, Subject.name)
    if faculty:
        sel = sel.where(Subject.faculty_id == faculty)
    if year >= 0:
        sel = sel.where(Subject.year == year)
    q = q.strip()
    if q:
        like = f"%{q}%"
        sel = sel.where(Subject.name.ilike(like) | Subject.name_km.ilike(like) | Subject.code.ilike(like))
    counts = dict(db.execute(select(Subject.faculty_id, func.count()).group_by(Subject.faculty_id)).all())
    return render(request, "subjects.html", user, db, rows=db.scalars(sel).all(), faculties=db.scalars(select(Faculty)).all(),
                  years=YEARS, f=faculty, y=year, q=q, counts=counts, total=sum(counts.values()))


@app.get("/subjects/template.xlsx")
def subjects_template(user: User = Depends(need_user), db: Session = Depends(get_db)):
    return xlsx(subject_io.workbook(db, False), "subjects_sample.xlsx")


@app.get("/subjects/export.xlsx")
def subjects_export(faculty: int = 0, user: User = Depends(need_user), db: Session = Depends(get_db)):
    return xlsx(subject_io.workbook(db, True, faculty), "subjects.xlsx")


@app.post("/subjects/import")
async def subjects_import(request: Request, file: UploadFile = File(), user: User = Depends(need_user),
                          db: Session = Depends(get_db)):
    res = subject_io.import_workbook(db, await file.read())
    audit(db, user, "import", "subject", None, f"ok={res['ok']} added={res.get('added')} updated={res.get('updated')}")
    db.commit()
    return render(request, "import_result.html", user, db, res=res, what="Subject import", back="/subjects")


@app.post("/subjects/add")
def subject_add(request: Request, name: str = Form(), faculty_id: int = Form(), year: int = Form(0), code: str = Form(""),
                name_km: str = Form(""), user: User = Depends(need_user), db: Session = Depends(get_db)):
    year = max(0, min(year, 6))
    if db.scalar(select(Subject).where(Subject.faculty_id == faculty_id, Subject.year == year, func.lower(Subject.name) == name.strip().lower())):
        flash(request, "This subject already exists for that faculty and year", True)
    else:
        db.add(Subject(name=name.strip(), faculty_id=faculty_id, year=year, code=code.strip() or None,
                       name_km=name_km.strip() or None))
        db.commit()
        flash(request, f"Subject {name.strip()} added")
    return go(f"/subjects?faculty={faculty_id}")


@app.post("/subjects/{sid}/update")
def subject_update(request: Request, sid: int, name: str = Form(), year: int = Form(0), code: str = Form(""),
                   name_km: str = Form(""), faculty_id: int = Form(0), user: User = Depends(need_user),
                   db: Session = Depends(get_db)):
    sj = db.get(Subject, sid)
    if not sj or not name.strip():
        return go("/subjects")
    sj.name, sj.year = name.strip(), max(0, min(year, 6))
    sj.code, sj.name_km = code.strip() or None, name_km.strip() or None
    if faculty_id and db.get(Faculty, faculty_id):
        sj.faculty_id = faculty_id
    audit(db, user, "update", "subject", sid, f"{sj.name} year {sj.year}")
    db.commit()
    return go(request.headers.get("referer") or "/subjects")


# ---------------- timetable (+ Excel in/out) ----------------
def find_conflicts(db, weekday, slot_id, class_id, teacher_id, room):
    out = []
    base = select(TimetableEntry).where(TimetableEntry.weekday == weekday, TimetableEntry.slot_id == slot_id)
    if db.scalar(base.where(TimetableEntry.teacher_id == teacher_id)):
        out.append("teacher already teaching in this slot")
    if db.scalar(base.where(TimetableEntry.class_id == class_id)):
        out.append("class already has a session in this slot")
    if room and db.scalar(base.where(TimetableEntry.room == room)):
        out.append(f"room {room} is already used in this slot")
    return out


@app.get("/timetable")
def timetable_page(request: Request, class_id: int = 0, user: User = Depends(need_user), db: Session = Depends(get_db)):
    classes = ro.active_classes(db)
    class_id = class_id or (classes[0].id if classes else 0)
    cls = db.get(ClassGroup, class_id)
    allslots = db.scalars(select(SessionSlot).order_by(SessionSlot.start)).all()
    wk = bool(cls and cls.shift == "weekend")
    slots = [s for s in allslots if (s.shift == "weekend") == wk] or allslots  # weekend class -> weekend sessions
    days = [(d, WEEKDAYS[d]) for d in ss.class_days(cls.shift if cls else None)]
    T = {t.id: t for t in db.scalars(select(Teacher))}
    S = {s.id: s for s in db.scalars(select(Subject))}
    grid = {}
    for e in db.scalars(select(TimetableEntry).where(TimetableEntry.class_id == class_id)):
        grid.setdefault((e.weekday, e.slot_id), []).append({"e": e, "t": T.get(e.teacher_id), "s": S.get(e.subject_id)})
    return render(request, "timetable.html", user, db, classes=classes, class_id=class_id, slots=slots, grid=grid, days=days,
                  teachers=[t for t in T.values() if cls and t.faculty_id == cls.faculty_id],
                  subjects=[s for s in S.values() if cls and s.faculty_id == cls.faculty_id and s.year in (0, cls.year)])


@app.get("/timetable/template.xlsx")
def tt_template(user: User = Depends(need_user), db: Session = Depends(get_db)):
    return xlsx(schedule_io.build_workbook(db, False), "teaching_schedule_template.xlsx")


@app.get("/timetable/export.xlsx")
def tt_export(user: User = Depends(need_user), db: Session = Depends(get_db)):
    return xlsx(schedule_io.build_workbook(db, True), "teaching_schedule.xlsx")


@app.post("/timetable/import")
async def tt_import(request: Request, file: UploadFile = File(), replace: str = Form(""),
                    user: User = Depends(need_user), db: Session = Depends(get_db)):
    try:
        res = schedule_io.import_workbook(db, await file.read(), replace=bool(replace))
    except Exception as e:
        log.exception("schedule import failed")
        res = {"ok": False, "errors": [f"Could not read the file: {e}"], "added": 0}
    audit(db, user, "import", "timetable", None, f"ok={res['ok']} added={res.get('added')} replace={bool(replace)}")
    db.commit()
    return render(request, "import_result.html", user, db, res=res, what="Schedule import", back="/timetable")


@app.post("/timetable/add")
def timetable_add(request: Request, class_id: int = Form(), weekday: int = Form(), slot_id: int = Form(),
                  subject_id: int = Form(), teacher_id: int = Form(), room: str = Form(""),
                  user: User = Depends(need_user), db: Session = Depends(get_db)):
    room = room.strip() or None
    conf = find_conflicts(db, weekday, slot_id, class_id, teacher_id, room)
    k, sl = db.get(ClassGroup, class_id), db.get(SessionSlot, slot_id)
    wp = ss.weekend_problem(k.shift if k else None, sl.shift if sl else None, weekday)
    if wp:
        conf.append(wp)
    if conf:
        flash(request, "Conflict: " + "; ".join(conf), True)
    else:
        e = TimetableEntry(weekday=weekday, slot_id=slot_id, class_id=class_id, subject_id=subject_id,
                           teacher_id=teacher_id, room=room)
        db.add(e)
        db.flush()
        audit(db, user, "create", "timetable", e.id, f"wd={weekday} slot={slot_id} class={class_id}")
        db.commit()
    return go(f"/timetable?class_id={class_id}")


@app.post("/timetable/{eid}/delete")
def timetable_delete(eid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    e = db.get(TimetableEntry, eid)
    cid = e.class_id
    audit(db, user, "delete", "timetable", eid)
    db.delete(e)
    db.commit()
    return go(f"/timetable?class_id={cid}")


# ---------------- teacher attendance ----------------
def _dt(s: str) -> datetime | None:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M") if s else None


def _recalc(db, r: TeacherAttendance):
    rules = cfgs.get_rules(db)
    st, en = ss.record_bounds(db, r)
    r.is_late, r.late_minutes = ss.calc_late(st, r.start_time, rules.late_after_min)
    if not r.is_late:
        r.late_minutes = 0
    if r.end_time:
        r.duration_min = ss.calc_duration_min(r.start_time, r.end_time)
        r.early_end = ss.calc_early_end(en, r.end_time, rules.early_end_min)
        r.status = r.status if r.status == "auto_closed" else "closed"
    else:
        r.duration_min, r.status = None, "open"


def _att_rows(db, d: date, faculty: int, teacher: int):
    q = select(TeacherAttendance).where(TeacherAttendance.day == d).order_by(TeacherAttendance.start_time)
    if teacher:
        q = q.where(TeacherAttendance.teacher_id == teacher)
    T = {t.id: t for t in db.scalars(select(Teacher))}
    slots = {s.id: s for s in db.scalars(select(SessionSlot))}
    C = {c.id: c for c in db.scalars(select(ClassGroup))}
    S = {s.id: s for s in db.scalars(select(Subject))}
    rows = [{"r": r, "t": T[r.teacher_id], "slot": slots[r.slot_id], "c": C.get(r.class_id), "s": S.get(r.subject_id)}
            for r in db.scalars(q) if not faculty or T[r.teacher_id].faculty_id == faculty]
    return rows, T, slots, C, S


@app.get("/attendance")
def attendance_page(request: Request, day: str = "", faculty: int = 0, teacher: int = 0,
                    user: User = Depends(need_user), db: Session = Depends(get_db)):
    d = date.fromisoformat(day) if day else ss.now_local().date()
    rows, T, slots, C, S = _att_rows(db, d, faculty, teacher)
    return render(request, "attendance.html", user, db, rows=rows, day=d, f=faculty, tid=teacher,
                  faculties=db.scalars(select(Faculty)).all(), teachers=list(T.values()), slots=list(slots.values()),
                  classes=list(C.values()), subjects=list(S.values()))


@app.get("/attendance/export.xlsx")
def attendance_export(day: str = "", faculty: int = 0, teacher: int = 0, user: User = Depends(need_user),
                      db: Session = Depends(get_db)):
    from openpyxl import Workbook
    d = date.fromisoformat(day) if day else ss.now_local().date()
    rows = _att_rows(db, d, faculty, teacher)[0]
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Teacher ID", "Teacher", "Faculty", "Session", "Class", "Subject", "Start", "End", "Minutes", "Late(min)", "Status", "Flags"])
    for x in rows:
        r = x["r"]
        ws.append([str(r.day), x["t"].teacher_code, x["t"].name, x["t"].faculty.name_en, x["slot"].label, x["c"].name if x["c"] else "",
                   x["s"].name if x["s"] else "", f"{r.start_time:%H:%M}", f"{r.end_time:%H:%M}" if r.end_time else "",
                   r.duration_min, r.late_minutes, r.status, r.flags])
    buf = io.BytesIO()
    wb.save(buf)
    return xlsx(buf.getvalue(), f"teacher_attendance_{d}.xlsx")


@app.get("/attendance/{rid}")
def attendance_edit_page(request: Request, rid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    r = db.get(TeacherAttendance, rid)
    if not r:
        return go("/attendance")
    logs = db.scalars(select(AuditLog).where(AuditLog.entity == "teacher_attendance", AuditLog.entity_id == rid)
                      .order_by(AuditLog.id.desc())).all()
    return render(request, "attendance_edit.html", user, db, r=r, t=db.get(Teacher, r.teacher_id),
                  slot=db.get(SessionSlot, r.slot_id), logs=logs)


@app.post("/attendance/{rid}")
def attendance_edit(request: Request, rid: int, start_time: str = Form(), end_time: str = Form(""),
                    flags: str = Form(""), note: str = Form(""), reason: str = Form(),
                    user: User = Depends(need_user), db: Session = Depends(get_db)):
    r = db.get(TeacherAttendance, rid)
    if not reason.strip():
        flash(request, "A reason is required for manual corrections", True)
        return go(f"/attendance/{rid}")
    fmt = lambda x: f"start={x.start_time:%H:%M} end={x.end_time:%H:%M}" if x.end_time else f"start={x.start_time:%H:%M} end=-"
    before = fmt(r)
    try:
        r.start_time, r.end_time = _dt(start_time), _dt(end_time)
    except ValueError:
        flash(request, "Invalid date/time", True)
        return go(f"/attendance/{rid}")
    if r.end_time and r.end_time < r.start_time:
        db.rollback()
        flash(request, "End time is before start time", True)
        return go(f"/attendance/{rid}")
    r.flags, r.note = flags, note or None
    r.missing_checkout = False if r.end_time else r.missing_checkout
    _recalc(db, r)
    audit(db, user, "edit", "teacher_attendance", rid, f"{before} -> {fmt(r)}; reason: {reason}")
    db.commit()
    flash(request, "Attendance updated and logged")
    return go(f"/attendance?day={r.day}")


@app.post("/attendance/add/manual")
def attendance_add(request: Request, teacher_id: int = Form(), day: str = Form(), slot_id: int = Form(),
                   class_id: int = Form(), subject_id: int = Form(), start_time: str = Form(),
                   end_time: str = Form(""), reason: str = Form(), user: User = Depends(need_user),
                   db: Session = Depends(get_db)):
    d = date.fromisoformat(day)
    if db.scalar(select(TeacherAttendance).where(TeacherAttendance.teacher_id == teacher_id,
                                                 TeacherAttendance.day == d, TeacherAttendance.slot_id == slot_id)):
        flash(request, "A record already exists for this teacher/day/session; edit it instead", True)
        return go(f"/attendance?day={d}")
    r = TeacherAttendance(teacher_id=teacher_id, day=d, slot_id=slot_id, class_id=class_id, subject_id=subject_id,
                          start_time=_dt(start_time), end_time=_dt(end_time), method="manual", status="open",
                          flags="manual", note=reason)
    db.add(r)
    db.flush()
    _recalc(db, r)
    audit(db, user, "manual_add", "teacher_attendance", r.id, f"reason: {reason}")
    db.commit()
    flash(request, "Manual record added")
    return go(f"/attendance?day={d}")


# ---------------- student attendance (admin view/edit) ----------------
@app.get("/student-attendance")
def sattend(request: Request, day: str = "", class_id: int = 0, user: User = Depends(need_user), db: Session = Depends(get_db)):
    d = date.fromisoformat(day) if day else ss.now_local().date()
    q = select(TeacherAttendance).where(TeacherAttendance.day == d).order_by(TeacherAttendance.start_time)
    if class_id:
        q = q.where(TeacherAttendance.class_id == class_id)
    T = {t.id: t for t in db.scalars(select(Teacher))}
    slots = {s.id: s for s in db.scalars(select(SessionSlot))}
    C = {c.id: c for c in db.scalars(select(ClassGroup))}
    rows = []
    for r in db.scalars(q):
        rows.append({"r": r, "t": T[r.teacher_id], "slot": slots[r.slot_id], "c": C[r.class_id], "s": sa.summary(db, r.id),
                     "sv": db.scalar(select(SessionSurvey).where(SessionSurvey.ta_id == r.id))})
    return render(request, "students_att.html", user, db, rows=rows, day=d, class_id=class_id, classes=list(C.values()))


@app.get("/student-attendance/{rid}")
def sattend_detail(request: Request, rid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    r = db.get(TeacherAttendance, rid)
    if not r:
        return go("/student-attendance")
    marks = sa.open_marks(db, r, f"admin:{user.username}")
    S = {s.id: s for s in db.scalars(select(Student).where(Student.class_id == r.class_id))}
    return render(request, "students_att_detail.html", user, db, c=db.get(ClassGroup, r.class_id), slot=db.get(SessionSlot, r.slot_id),
                  t=db.get(Teacher, r.teacher_id), day=r.day, rows=[(m, S[m.student_id]) for m in marks if m.student_id in S], statuses=sa.STATUSES,
                  sv=db.scalar(select(SessionSurvey).where(SessionSurvey.ta_id == rid)))


@app.post("/student-attendance/{rid}")
async def sattend_save(request: Request, rid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    form = await request.form()
    changed = 0
    for m in db.scalars(select(StudentAttendance).where(StudentAttendance.ta_id == rid)):
        new = form.get(f"st_{m.student_id}")
        note = (form.get(f"note_{m.student_id}") or "").strip() or None
        if new in sa.STATUSES and (new != m.status or note != m.note):
            sa.set_status(db, None, rid, m.student_id, new, by=f"admin:{user.username}", note=note)
            changed += 1
    audit(db, user, "edit", "student_attendance", rid, f"{changed} students changed")
    db.commit()
    flash(request, f"Saved ({changed} changed)")
    return go(f"/student-attendance/{rid}")


# ---------------- leave ----------------
@app.get("/leave")
def leave_page(request: Request, status: str = "pending", user: User = Depends(need_user), db: Session = Depends(get_db)):
    q = select(LeaveRequest).order_by(LeaveRequest.id.desc()).limit(300)
    if status != "all":
        q = q.where(LeaveRequest.status == status)
    T = {t.id: t for t in db.scalars(select(Teacher))}
    return render(request, "leave.html", user, db, rows=[{"l": l, "t": T[l.teacher_id]} for l in db.scalars(q)], st=status)


@app.post("/leave/{lid}/decide")
def leave_decide(request: Request, lid: int, decision: str = Form(), comment: str = Form(""),
                 user: User = Depends(need_user), db: Session = Depends(get_db)):
    l = db.get(LeaveRequest, lid)
    try:
        lv.decide(db, l, decision == "approve", f"web:{user.username}", comment or None)
    except ValueError:
        flash(request, "Already decided", True)
        return go("/leave")
    t = db.get(Teacher, l.teacher_id)
    audit(db, user, decision, "leave", lid, f"{t.name} {l.date_from}->{l.date_to}")
    db.commit()
    mark = "✅ Approved / អនុម័ត" if l.status == "approved" else "❌ Rejected / បដិសេធ"
    notify_telegram(t.telegram_id, f"📝 {l.date_from:%d %b}→{l.date_to:%d %b}: {mark}" + (f"\n{comment}" if comment else ""))
    flash(request, f"Leave {l.status}")
    return go("/leave")


# ---------------- edit students / leave ----------------
@app.get("/students/{sid}")
def student_edit_page(request: Request, sid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    st = db.get(Student, sid)
    if not st:
        return go("/classes")
    classes = [c for c in db.scalars(select(ClassGroup).order_by(ClassGroup.faculty_id, ClassGroup.year, ClassGroup.name))
               if c.active or c.id == st.class_id]
    return render(request, "student_edit.html", user, db, s=st, classes=classes, statuses=ro.STATUSES, week=sv.class_week(db, st.class_id),
                  att=ssf.my_attendance(db, st, limit=12), missing=prof.student_missing(st), fp=seats.fingerprint(st))


@app.post("/students/{sid}")
def student_edit(request: Request, sid: int, student_code: str = Form(), name: str = Form(), phone: str = Form(""),
                 class_id: int = Form(), lang: str = Form("km"), gender: str = Form(""), dob: str = Form(""),
                 email: str = Form(""), address: str = Form(""), parent_name: str = Form(""), parent_phone: str = Form(""),
                 note: str = Form(""), status: str = Form(""), user: User = Depends(need_user), db: Session = Depends(get_db)):
    st = db.get(Student, sid)
    if not st:
        return go("/classes")
    code = student_code.strip()
    if not code or not name.strip():
        flash(request, "Student ID and name are required", True)
        return go(f"/students/{sid}")
    if db.scalar(select(Student).where(Student.student_code == code, Student.id != sid)):
        flash(request, f"Student ID {code} is already used by another student", True)
        return go(f"/students/{sid}")
    if not db.get(ClassGroup, class_id):
        flash(request, "Class not found", True)
        return go(f"/students/{sid}")
    before = f"{st.student_code} {st.name} class={st.class_id}"
    st.student_code, st.name, st.phone = code, name.strip(), phone.strip() or None
    st.class_id, st.lang = class_id, ("en" if lang == "en" else "km")
    st.gender, st.dob, st.email = prof.gender(gender), prof.parse_day(dob), email.strip() or None
    st.address, st.parent_name, st.parent_phone = address.strip() or None, parent_name.strip() or None, parent_phone.strip() or None
    st.note = note.strip() or None
    if status:
        ro.set_status(st, status, ss.now_local().date())
    audit(db, user, "update", "student", sid, f"{before} -> {st.student_code} {st.name} class={st.class_id}")
    db.commit()
    flash(request, "Student saved")
    return go(f"/classes/{st.class_id}")


@app.get("/leave/{lid}/edit")
def leave_edit_page(request: Request, lid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    l = db.get(LeaveRequest, lid)
    if not l:
        return go("/leave?status=all")
    teachers = db.scalars(select(Teacher).order_by(Teacher.name)).all()
    return render(request, "leave_edit.html", user, db, l=l, t=db.get(Teacher, l.teacher_id), teachers=teachers,
                  kinds=lv.KINDS, statuses=["pending", "approved", "rejected", "cancelled"])


@app.post("/leave/{lid}/edit")
def leave_edit(request: Request, lid: int, kind: str = Form(), date_from: str = Form(), date_to: str = Form(),
               reason: str = Form(""), status: str = Form(), comment: str = Form(""), substitute_id: int = Form(0),
               user: User = Depends(need_user), db: Session = Depends(get_db)):
    l = db.get(LeaveRequest, lid)
    if not l:
        return go("/leave?status=all")
    try:
        a, b = date.fromisoformat(date_from), date.fromisoformat(date_to)
    except ValueError:
        flash(request, "Invalid date", True)
        return go(f"/leave/{lid}/edit")
    if b < a:
        flash(request, "End date is before start date", True)
        return go(f"/leave/{lid}/edit")
    if status not in ("pending", "approved", "rejected", "cancelled"):
        status = l.status
    before = f"{l.kind} {l.date_from}->{l.date_to} {l.status}"
    if status != l.status and status in ("approved", "rejected"):
        l.decided_by, l.decided_at = f"web:{user.username}", ss.now_local()
    l.kind = kind if kind in lv.KINDS else "other"
    l.date_from, l.date_to, l.status = a, b, status
    l.reason, l.comment = reason.strip() or None, comment.strip() or None
    l.substitute_id = substitute_id if substitute_id and db.get(Teacher, substitute_id) else None
    audit(db, user, "update", "leave", lid, f"{before} -> {l.kind} {a}->{b} {status}")
    db.commit()
    flash(request, "Leave request saved")
    return go("/leave?status=all")


# ---------------- delete anything (confirm page -> backup -> delete with linked data) ----------------
def _delete_back(db: Session, kind: str, obj) -> str:
    return {"teacher": "/teachers", "class": "/classes", "subject": "/subjects", "leave": "/leave?status=all",
            "campus": "/settings#campus",
            "student": f"/classes/{getattr(obj, 'class_id', 0)}",
            "attendance": f"/attendance?day={getattr(obj, 'day', '')}"}.get(kind, "/")


def _delete_target(db: Session, kind: str, oid: int):
    return db.get(purge.MODEL[kind], oid) if kind in purge.KINDS else None


@app.get("/delete/{kind}/{oid}")
def delete_confirm(request: Request, kind: str, oid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    obj = _delete_target(db, kind, oid)
    if obj is None:
        flash(request, "Already deleted or not found", True)
        return go("/")
    return render(request, "delete_confirm.html", user, db, kind=kind, oid=oid, what=purge.label(db, kind, obj),
                  counts=purge.impact(db, kind, oid), block=purge.blocked(db, kind, oid), back=_delete_back(db, kind, obj))


@app.post("/delete/{kind}/{oid}")
def delete_do(request: Request, kind: str, oid: int, sure: str = Form(""), user: User = Depends(need_user),
              db: Session = Depends(get_db)):
    obj = _delete_target(db, kind, oid)
    if obj is None:
        flash(request, "Already deleted or not found", True)
        return go("/")
    back, what = _delete_back(db, kind, obj), purge.label(db, kind, obj)
    reason = purge.blocked(db, kind, oid)
    if reason:
        flash(request, reason, True)
        return go(back)
    if sure != "1":
        flash(request, "Tick the box to confirm the delete", True)
        return go(f"/delete/{kind}/{oid}")
    counts = purge.impact(db, kind, oid)
    try:
        bk = backup.backup_now(int(cfgs.get_text(db, "backup_keep", "30") or 30))
    except Exception:
        log.exception("backup before delete failed")
        flash(request, "Could not make a backup first, so nothing was deleted. Check Settings → Backup.", True)
        return go(back)
    purge.delete(db, kind, oid)
    detail = what + ("; also " + ", ".join(f"{v} {k}" for k, v in counts.items()) if counts else "")
    audit(db, user, "delete", kind, oid, detail + (f"; backup {os.path.basename(bk)}" if bk else ""))
    db.commit()
    flash(request, f"Deleted {what}" + (f" (+ {sum(counts.values())} linked records)" if counts else "")
          + (". A backup was made first." if bk else ""))
    return go(back)


# ---------------- map ----------------
@app.get("/map")
def map_page(request: Request, day: str = "", user: User = Depends(need_user), db: Session = Depends(get_db)):
    d = date.fromisoformat(day) if day else ss.now_local().date()
    T = {t.id: t for t in db.scalars(select(Teacher))}
    pts = [{"lat": r.in_lat, "lng": r.in_lng, "name": T[r.teacher_id].name, "t": f"{r.start_time:%H:%M}", "d": round(r.in_distance_m or 0),
            "late": r.is_late, "flag": r.flags} for r in db.scalars(select(TeacherAttendance).where(TeacherAttendance.day == d))
           if r.in_lat is not None]
    camps = [{"name": c.name, "lat": c.lat, "lng": c.lng, "radius": c.radius_m} for c in db.scalars(select(Campus).where(Campus.active == True))]  # noqa: E712
    return render(request, "map.html", user, db, day=d, points=pts, campuses=camps)


# ---------------- settings ----------------
@app.get("/settings")
def settings_page(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    camps = db.scalars(select(Campus).order_by(Campus.id)).all()
    return render(request, "settings.html", user, db, campuses=camps, labels=cfgs.LABELS, rules=cfgs.get_all(db),
                  campuses_json=[{"id": c.id, "name": c.name, "lat": c.lat, "lng": c.lng, "radius_m": c.radius_m, "active": c.active} for c in camps],
                  slots=db.scalars(select(SessionSlot).order_by(SessionSlot.start)).all(),
                  holidays=db.scalars(select(Holiday).order_by(Holiday.day)).all(), backups=backup.list_backups(),
                  repo=upd.get_repo(db), auto_upd=cfgs.get_text(db, "update_auto", "1") == "1", upd_cache=upd.cached(db),
                  token_set=bool(config.bot_token), data_dir=str(paths.DATA_DIR), frozen=paths.FROZEN,
                  custom_logo=_logo_file() is not None, dest=backup.dest_cfg(db),
                  headless=paths.HEADLESS, image=f"ghcr.io/{upd.get_repo(db).lower()}:latest" if upd.get_repo(db) else "")


@app.post("/settings/rules")
async def rules_save(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    form = await request.form()
    for k in cfgs.DEFAULTS:
        try:
            v = int(float(form.get(k, cfgs.DEFAULTS[k])))
        except ValueError:
            continue
        v = max(0, min(v, 1 if k in cfgs.BOOL_KEYS else 23 if k == "report_daily_hour" else 10000))
        cfgs.set_value(db, k, v)
    audit(db, user, "update", "settings", None, "rules")
    db.commit()
    flash(request, "Rules saved")
    return go("/settings#rules")


@app.post("/settings/campus/save")
def campus_save(request: Request, campus_id: str = Form(), name: str = Form(), lat: float = Form(), lng: float = Form(),
                radius_m: float = Form(), active: str = Form("1"), user: User = Depends(need_user), db: Session = Depends(get_db)):
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or not (20 <= radius_m <= 2000):
        flash(request, "Invalid coordinates or radius (20-2000 m)", True)
        return go("/settings#campus")
    c = Campus(name=name, lat=lat, lng=lng, radius_m=radius_m) if campus_id == "new" else db.get(Campus, int(campus_id))
    if campus_id == "new":
        db.add(c)
    c.name, c.lat, c.lng, c.radius_m, c.active = name, lat, lng, radius_m, active == "1"
    db.flush()
    audit(db, user, "update", "campus", c.id, f"{lat},{lng} r={radius_m}")
    db.commit()
    flash(request, "Campus saved - check-ins now use this location")
    return go("/settings#campus")


@app.post("/settings/slot/add")
def slot_add(request: Request, shift: str = Form(), start: str = Form(), end: str = Form(), user: User = Depends(need_user),
             db: Session = Depends(get_db)):
    if shift not in ss.SHIFTS:
        flash(request, "Unknown shift", True)
        return go("/settings#sessions")
    try:
        a, b = time.fromisoformat(start), time.fromisoformat(end)
    except ValueError:
        flash(request, "Enter start and end time", True)
        return go("/settings#sessions")
    if b <= a:
        flash(request, "End must be after start", True)
        return go("/settings#sessions")
    n = (db.scalar(select(func.max(SessionSlot.number)).where(SessionSlot.shift == shift)) or 0) + 1
    s = SessionSlot(shift=shift, number=n, start=a, end=b)
    db.add(s)
    db.flush()
    audit(db, user, "create", "session_slot", s.id, f"{shift} {n} {start}-{end}")
    db.commit()
    flash(request, f"Session {shift} {n} added")
    return go("/settings#sessions")


@app.post("/settings/slot/{sid}")
def slot_edit(request: Request, sid: int, start: str = Form(), end: str = Form(), user: User = Depends(need_user),
              db: Session = Depends(get_db)):
    s = db.get(SessionSlot, sid)
    a, b = time.fromisoformat(start), time.fromisoformat(end)
    if b <= a:
        flash(request, "End must be after start", True)
        return go("/settings#sessions")
    s.start, s.end = a, b
    audit(db, user, "update", "session_slot", sid, f"{start}-{end}")
    db.commit()
    flash(request, "Session time saved")
    return go("/settings#sessions")


@app.post("/settings/slot/{sid}/delete")
def slot_delete(request: Request, sid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    s = db.get(SessionSlot, sid)
    if not s:
        return go("/settings#sessions")
    used = db.scalar(select(func.count()).select_from(TimetableEntry).where(TimetableEntry.slot_id == sid)) or 0
    used += db.scalar(select(func.count()).select_from(TeacherAttendance).where(
        (TeacherAttendance.slot_id == sid) | (TeacherAttendance.end_slot_id == sid))) or 0
    if used:
        flash(request, f"{s.shift} {s.number} is used by the timetable or attendance records - it cannot be deleted "
                       "(change its time instead)", True)
        return go("/settings#sessions")
    audit(db, user, "delete", "session_slot", sid, f"{s.shift} {s.number}")
    db.delete(s)
    db.commit()
    flash(request, "Session deleted")
    return go("/settings#sessions")


@app.post("/settings/holiday/add")
def holiday_add(request: Request, day: str = Form(), name: str = Form(""), user: User = Depends(need_user),
                db: Session = Depends(get_db)):
    d = date.fromisoformat(day)
    if not db.scalar(select(Holiday).where(Holiday.day == d)):
        db.add(Holiday(day=d, name=name))
        db.commit()
    return go("/settings#holidays")


@app.post("/settings/holiday/{hid}/delete")
def holiday_delete(hid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    db.delete(db.get(Holiday, hid))
    db.commit()
    return go("/settings#holidays")


@app.post("/settings/backup/now")
def backup_now(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    out, pushed = backup.backup_and_push(db)
    audit(db, user, "backup", "system", None, out or "failed")
    db.commit()
    bad = [f"{n}: {m}" for n, ok, m in pushed if not ok]
    if not out:
        flash(request, "Backup only works with the SQLite database", True)
    elif bad:
        flash(request, f"Backup created, but copy failed - " + "; ".join(bad), True)
    else:
        flash(request, f"Backup created: {os.path.basename(out)}" + (f" · copied to {len(pushed)} extra destination(s)" if pushed else ""))
    return go("/settings#backup")


@app.post("/settings/backup/destinations")
def backup_dest_save(request: Request, folder_on: str = Form(""), folder: str = Form(""), dav_on: str = Form(""),
                     dav_url: str = Form(""), dav_user: str = Form(""), dav_pass: str = Form(""), keep: int = Form(30),
                     user: User = Depends(need_user), db: Session = Depends(get_db)):
    if folder.strip().lower().startswith(("http://", "https://")):
        flash(request, "That is a web link. 'Another folder' needs a folder on this computer: install Google Drive for desktop "
                       "and use e.g. G:\\My Drive\\PPI-Backups (or the NAS drive Z:\\PPI-Backups).", True)
        return go("/settings#backup")
    cfgs.set_text(db, "backup_folder_on", "1" if folder_on else "0")
    cfgs.set_text(db, "backup_folder", folder.strip().strip('"'))
    cfgs.set_text(db, "backup_webdav_on", "1" if dav_on else "0")
    cfgs.set_text(db, "backup_webdav_url", dav_url.strip())
    cfgs.set_text(db, "backup_webdav_user", dav_user.strip())
    cfgs.set_text(db, "backup_keep", str(max(1, min(keep, 365))))
    if dav_pass:
        paths.write_env("WEBDAV_PASSWORD", dav_pass)  # password lives in .env, never in the database or logs
    audit(db, user, "update", "settings", None, "backup destinations")
    db.commit()
    flash(request, "Backup destinations saved")
    return go("/settings#backup")


@app.post("/settings/backup/test")
def backup_dest_test(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    res = backup.test_destinations(db)
    bad = [f"{n}: {m}" for n, ok, m in res if not ok]
    flash(request, ("Test failed - " + "; ".join(bad)) if bad else "Test OK: " + ", ".join(n for n, _, _ in res), bool(bad))
    return go("/settings#backup")


@app.post("/settings/backup/upload")
def backup_upload(request: Request, file: UploadFile = File(), user: User = Depends(need_user), db: Session = Depends(get_db)):
    """An old backup from another computer: check it, add it to the list, then ask for confirmation."""
    try:
        name = restore.store_upload(file.file)
    except restore.BadBackup as e:
        flash(request, str(e), True)
        return go("/settings#backup")
    audit(db, user, "import", "backup", None, f"uploaded {name}")
    db.commit()
    return go(f"/settings/backup/restore/{name}")


def _restore_source(db: Session, name: str) -> tuple[str, str]:
    live = restore.live_path(db)
    if not live:
        raise restore.BadBackup("Restore only works with the SQLite database")
    if name not in [b[0] for b in backup.list_backups()]:  # whitelist: no path traversal
        raise restore.BadBackup("This backup is not in the list any more")
    return os.path.join(backup.BACKUP_DIR, name), live


@app.get("/settings/backup/restore/{name}")
def restore_page(request: Request, name: str, user: User = Depends(need_user), db: Session = Depends(get_db)):
    try:
        path, live = _restore_source(db, name)
        info = restore.inspect_zip(path)
    except restore.BadBackup as e:
        flash(request, str(e), True)
        return go("/settings#backup")
    return render(request, "restore.html", user, db, zip_name=name, info=info, now=restore.live_counts(live))


@app.post("/settings/backup/restore/{name}")
def restore_run(request: Request, name: str, password: str = Form(""), sure: str = Form(""), keep_login: str = Form(""),
                user: User = Depends(need_user), db: Session = Depends(get_db)):
    if not sure or not verify_password(password, user.password_hash):
        flash(request, "Nothing was changed: " + ("wrong password" if sure else "tick the box to confirm"), True)
        return go(f"/settings/backup/restore/{name}")
    login = (user.username, user.password_hash)
    try:
        path, live = _restore_source(db, name)
        db.close()  # end this request's own read transaction first
        info = restore.restore(path, live, login if keep_login else None)
    except restore.BadBackup as e:
        flash(request, str(e), True)
        return go("/settings#backup")
    db.add(AuditLog(at=ss.now_local(), actor=f"web:{login[0]}", action="restore", entity="system", entity_id=None,
                    detail=f"restored {name}; previous data: {info['safety']}"))
    db.commit()
    log.warning("Backup %s restored by %s, previous data in %s", name, login[0], info["safety"])
    lang = request.session.get("lang", "en")
    request.session.clear()  # user ids may belong to someone else in the restored data
    request.session["lang"] = lang
    flash(request, f"Backup restored. Sign in with a login from that backup. Previous data: {info['safety']}"
          + (f" ({info['photo_errors']} photo(s) could not be copied)" if info["photo_errors"] else ""), bool(info["photo_errors"]))
    return go("/login")


@app.get("/backups/{name}")
def backup_download(name: str, user: User = Depends(need_user)):
    if name not in [b[0] for b in backup.list_backups()]:  # whitelist: no path traversal
        return HTMLResponse("Not found", status_code=404)
    return FileResponse(os.path.join(backup.BACKUP_DIR, name), filename=name)


@app.get("/audit")
def audit_page(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    return render(request, "audit.html", user, db, rows=db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(300)).all())


# ---------------- branding, about & updates ----------------
@app.get("/brand/logo")
def brand_logo():
    f = _logo_file()
    if f:
        return Response(f.read_bytes(), media_type={"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[f.suffix[1:]],
                        headers={"Cache-Control": "no-cache"})
    return Response((paths.resource("app", "web", "static", "logo.png")).read_bytes(), media_type="image/png")


@app.get("/favicon.ico")
def favicon():
    return Response(paths.resource("app", "web", "static", "favicon.ico").read_bytes(), media_type="image/x-icon")


@app.post("/settings/logo")
async def logo_upload(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    form = await request.form()
    up = form.get("file")
    data = await up.read() if up is not None and hasattr(up, "read") else b""
    ext = "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "jpg" if data[:3] == b"\xff\xd8\xff" else \
        "webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else ""
    if not ext or len(data) > 1_500_000:
        flash(request, "Logo must be a PNG, JPG or WEBP image under 1.5 MB", True)
        return go("/settings#look")
    paths.BRAND_DIR.mkdir(parents=True, exist_ok=True)
    for old in paths.BRAND_DIR.glob("logo.*"):
        old.unlink()
    (paths.BRAND_DIR / f"logo.{ext}").write_bytes(data)
    audit(db, user, "update", "logo", None, ext)
    db.commit()
    flash(request, "Logo updated")
    return go("/settings#look")


@app.post("/settings/logo/reset")
def logo_reset(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    for old in paths.BRAND_DIR.glob("logo.*"):
        old.unlink()
    audit(db, user, "reset", "logo", None, "")
    db.commit()
    flash(request, "Default logo restored")
    return go("/settings#look")


@app.post("/settings/about")
def about_save(request: Request, repo: str = Form(""), auto: str = Form(""), user: User = Depends(need_user),
               db: Session = Depends(get_db)):
    repo = repo.strip().removeprefix("https://github.com/").strip("/")
    if repo and not upd.REPO_RE.match(repo):
        flash(request, "Repository must look like owner/name", True)
        return go("/settings#about")
    cfgs.set_text(db, "github_repo", repo)
    cfgs.set_text(db, "update_auto", "1" if auto else "0")
    audit(db, user, "update", "settings", None, "updates")
    db.commit()
    flash(request, "Saved")
    return go("/settings#about")


@app.post("/api/update/check")
def update_check(user: User = Depends(need_user), db: Session = Depends(get_db)):
    return upd.check_and_store(db)


@app.post("/settings/bot-token")
def bot_token_save(request: Request, token: str = Form(), user: User = Depends(need_user), db: Session = Depends(get_db)):
    token = token.strip()
    if not re.fullmatch(r"\d{6,}:[A-Za-z0-9_-]{30,}", token):
        flash(request, "That does not look like a bot token (from @BotFather): 123456789:AA...", True)
        return go("/settings#about")
    paths.write_env("BOT_TOKEN", token)
    audit(db, user, "update", "settings", None, "bot token changed")  # the token itself is never logged
    db.commit()
    flash(request, "Bot token saved. The bot connects within ~30 seconds (installed app) - otherwise restart the bot.")
    return go("/settings#about")


# ---------------- reports ----------------
def _report_ctx(db: Session, q: dict) -> dict:
    """Shared by the page, exports and Telegram send. q = query/form values."""
    today = datetime.now(config.tz).date() if hasattr(config, "tz") else date.today()
    start, end = rp.parse_date(q.get("start")), rp.parse_date(q.get("end"))
    if q.get("range"):
        start, end = rp.quick_range(q["range"], today)
    elif "start" not in q and "end" not in q:
        start, end = rp.quick_range("month", today)
    g = lambda k: int(q.get(k) or 0) if str(q.get(k) or "0").lstrip("-").isdigit() else 0
    return dict(start=start, end=end, today=today, teacher_id=g("teacher_id"), faculty_id=g("faculty_id"), class_id=g("class_id"),
                subject_id=g("subject_id"), year=g("year"), group=q.get("group") if q.get("group") in rp.GROUPS else "total",
                by=q.get("by") if q.get("by") in rp.STU_BY else "student", sort=q.get("sort") or "name")


def _period_text(c: dict) -> str:
    if not c["start"] and not c["end"]:
        return "All time"
    return f"{c['start'] or '…'} → {c['end'] or '…'}"


def _teacher_report(db: Session, c: dict):
    cfg = rp.ReportCfg.load(db)
    rows = rp.teacher_rows(db, c["start"], c["end"], cfg, c["teacher_id"], c["faculty_id"], c["class_id"], c["subject_id"])
    summ = rp.sort_summary(rp.teacher_summary(rows, c["group"], cfg), c["sort"])
    return cfg, rows, summ, rp.totals(summ, cfg)


def _student_report(db: Session, c: dict):
    rows = rp.student_rows(db, c["start"], c["end"], c["class_id"], c["faculty_id"], c["year"], c["subject_id"], c["teacher_id"])
    summ = rp.sort_student(rp.student_summary(rows, c["by"]), c["sort"] if c["sort"] in ("pct", "absent", "name") else "name")
    return rows, summ


def _build_files(db: Session, kind: str, fmt: str, c: dict) -> tuple[str, bytes, str]:
    """-> (filename, bytes, media_type)"""
    per = _period_text(c)
    stamp = f"{c['start'] or 'all'}_{c['end'] or 'all'}"
    if kind == "teachers":
        cfg, rows, summ, tot = _teacher_report(db, c)
        title, sub = "Teacher teaching-time report", f"{per} · {rp.GROUPS[c['group']]}"
        if fmt == "pdf":
            return f"teacher_report_{stamp}.pdf", rp.teacher_pdf(summ, tot, title, sub, cfg), "application/pdf"
        return (f"teacher_report_{stamp}.xlsx", rp.teacher_xlsx(rows, summ, tot, title, sub, cfg),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    rows, summ = _student_report(db, c)
    title, sub = "Student attendance report", f"{per} · {rp.STU_BY[c['by']]}"
    if fmt == "pdf":
        return f"student_report_{stamp}.pdf", rp.student_pdf(summ, c["by"], title, sub), "application/pdf"
    return (f"student_report_{stamp}.xlsx", rp.student_xlsx(rows, summ, c["by"], title, sub),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/reports")
def reports_page(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    q = dict(request.query_params)
    kind = q.get("kind", "teachers")
    c = _report_ctx(db, q)
    ctx = dict(kind=kind, c=c, q=q, cfg=rp.ReportCfg.load(db), bases=rp.BASES, groups=rp.GROUPS, stu_by=rp.STU_BY,
               teachers=db.scalars(select(Teacher).order_by(Teacher.name)).all(), faculties=db.scalars(select(Faculty)).all(),
               classes=db.scalars(select(ClassGroup).order_by(ClassGroup.faculty_id, ClassGroup.year, ClassGroup.name)).all(),
               subjects=db.scalars(select(Subject).order_by(Subject.faculty_id, Subject.year, Subject.name)).all(),
               years=YEARS, admins=tgs.admin_chat_ids(db), auto=cfgs.get_text(db, "report_auto", "off"),
               qs=request.url.query)
    if kind == "students":
        rows, summ = _student_report(db, c)
        ctx.update(rows=rows, summ=summ, n=len(rows))
    else:
        cfg, rows, summ, tot = _teacher_report(db, c)
        ctx.update(rows=rows, summ=summ, tot=tot, n=len(rows))
    return render(request, "reports.html", user, db, **ctx)


@app.get("/reports/export")
def reports_export(request: Request, fmt: str = "xlsx", kind: str = "teachers", user: User = Depends(need_user),
                   db: Session = Depends(get_db)):
    c = _report_ctx(db, dict(request.query_params))
    name, data, mt = _build_files(db, kind, "pdf" if fmt == "pdf" else "xlsx", c)
    audit(db, user, "export", "report", None, name)
    db.commit()
    return Response(data, media_type=mt, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/reports/send")
async def reports_send(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    form = dict(await request.form())
    kind = form.get("kind", "teachers")
    c = _report_ctx(db, form)
    files = []
    for fmt in (["pdf", "xlsx"] if form.get("both") else [form.get("fmt", "pdf")]):
        n, d, _ = _build_files(db, kind, fmt, c)
        files.append((n, d))
    caption = f"{'Teacher teaching-time' if kind == 'teachers' else 'Student attendance'} report\n{_period_text(c)}"
    res = tgs.send_to_admins(db, files, caption)
    ok = [r for r in res if r[1]]
    audit(db, user, "send_report", "telegram", None, f"{len(ok)}/{len(res)} ok")
    db.commit()
    if ok and len(ok) == len(res):
        flash(request, "Report sent to " + ", ".join(sorted({r[0] for r in ok})) + " on Telegram")
    else:
        flash(request, "Telegram: " + "; ".join(f"{r[0]}: {r[2]}" for r in res if not r[1]), True)
    return go("/reports?" + "&".join(f"{k}={v}" for k, v in form.items() if k not in ("fmt", "both") and v != ""))


@app.post("/reports/settings")
def reports_settings(request: Request, basis: str = Form("capped"), min_minutes: int = Form(0), period_min: int = Form(90),
                     auto: str = Form("off"), user: User = Depends(need_user), db: Session = Depends(get_db)):
    rp.save_cfg(db, basis, min_minutes, period_min)
    cfgs.set_text(db, "report_auto", auto if auto in ("off", "weekly", "monthly") else "off")
    audit(db, user, "update", "settings", None, "report calculation")
    db.commit()
    flash(request, "Report settings saved")
    return go(request.headers.get("referer") or "/reports")


# ---------------- academic calendar (v3.4) ----------------
def _month(y: int, m: int) -> tuple[date, date]:
    first = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return first, nxt - timedelta(days=1)


@app.get("/calendar")
def calendar_page(request: Request, month: str = "", user: User = Depends(need_user), db: Session = Depends(get_db)):
    today = ss.now_local().date()
    try:
        y, m = (int(x) for x in month.split("-")) if month else (today.year, today.month)
        first, last = _month(y, m)
    except ValueError:
        first, last = _month(today.year, today.month)
    events = ss.calendar_events(db, first, last)
    holidays = {h.day: h for h in db.scalars(select(Holiday).where(Holiday.day >= first, Holiday.day <= last))}
    start = first - timedelta(days=first.weekday())
    weeks, d = [], start
    while d <= last or d.weekday() != 0:
        if d.weekday() == 0:
            weeks.append([])
        evs = [e for e in events if e.start <= d <= e.end]
        weeks[-1].append({"d": d, "in": d.month == first.month, "today": d == today, "evs": evs,
                          "holiday": holidays.get(d), "no_class": ss.no_class_reason(db, d)})
        d += timedelta(days=1)
    prev_m = (first - timedelta(days=1)).strftime("%Y-%m")
    next_m = (last + timedelta(days=1)).strftime("%Y-%m")
    all_events = db.scalars(select(CalendarEvent).order_by(CalendarEvent.start.desc())).all()
    return render(request, "calendar.html", user, db, weeks=weeks, first=first, prev_m=prev_m, next_m=next_m,
                  events=all_events, kinds=ss.CAL_KINDS, faculties=db.scalars(select(Faculty)).all())


@app.post("/calendar/add")
def calendar_add(request: Request, name: str = Form(), kind: str = Form("holiday"), start: str = Form(), end: str = Form(""),
                 faculty_id: int = Form(0), note: str = Form(""), user: User = Depends(need_user), db: Session = Depends(get_db)):
    a, b = prof.parse_day(start), prof.parse_day(end) or prof.parse_day(start)
    if not a or not b or b < a or kind not in ss.CAL_KINDS or not name.strip():
        flash(request, "Name, type and a valid date range are required (end on or after start)", True)
        return go("/calendar")
    e = CalendarEvent(name=name.strip(), kind=kind, start=a, end=b, faculty_id=faculty_id or None, note=note.strip() or None)
    db.add(e)
    db.flush()
    audit(db, user, "create", "calendar", e.id, f"{kind} {a}->{b} {name}")
    db.commit()
    flash(request, f"Added: {e.name}")
    return go(f"/calendar?month={a:%Y-%m}")


@app.post("/calendar/{eid}/delete")
def calendar_delete(request: Request, eid: int, user: User = Depends(need_user), db: Session = Depends(get_db)):
    e = db.get(CalendarEvent, eid)
    if e:
        audit(db, user, "delete", "calendar", eid, f"{e.kind} {e.start}->{e.end} {e.name}")
        db.delete(e)
        db.commit()
        flash(request, "Calendar entry deleted")
    return go("/calendar")


CAL_HEAD = ["name", "type", "start (YYYY-MM-DD)", "end (YYYY-MM-DD)", "faculty (empty = all)", "note"]


@app.get("/calendar/template.xlsx")
def calendar_template(user: User = Depends(need_user), db: Session = Depends(get_db)):
    from openpyxl import Workbook
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    ws = wb.active
    ws.title = "Calendar"
    ws.append(CAL_HEAD)
    rows = db.scalars(select(CalendarEvent).order_by(CalendarEvent.start)).all()
    F = {f.id: f.name_en for f in db.scalars(select(Faculty))}
    for e in rows:
        ws.append([e.name, e.kind, e.start, e.end, F.get(e.faculty_id, ""), e.note or ""])
    if not rows:
        y = ss.now_local().year
        ws.append(["Semester 1", "semester", date(y, 1, 5), date(y, 5, 30), "", "example - edit or delete"])
        ws.append(["Khmer New Year", "holiday", date(y, 4, 14), date(y, 4, 16), "", "example"])
        ws.append(["Final exams", "exam", date(y, 5, 18), date(y, 5, 29), "", "example"])
    dv = DataValidation(type="list", formula1='"' + ",".join(ss.CAL_KINDS) + '"', allow_blank=False)
    ws.add_data_validation(dv)
    dv.add("B2:B1000")
    for col, w in zip("ABCDEF", (30, 12, 18, 18, 24, 30)):
        ws.column_dimensions[col].width = w
    help_ = wb.create_sheet("Help")
    for k, v in ss.CAL_KINDS.items():
        help_.append([k, v])
    help_.append([])
    help_.append(["faculty", "Exact faculty name: " + ", ".join(F.values())])
    buf = io.BytesIO()
    wb.save(buf)
    return xlsx(buf.getvalue(), "academic_calendar.xlsx")


@app.post("/calendar/import")
async def calendar_import(request: Request, file: UploadFile = File(), replace: str = Form(""),
                          user: User = Depends(need_user), db: Session = Depends(get_db)):
    """All rows are checked first; nothing is saved unless every row is valid."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(await file.read()), read_only=True, data_only=True)
    except Exception:
        flash(request, "Could not read this file. Use the .xlsx template.", True)
        return go("/calendar")
    F = {f.name_en.lower(): f.id for f in db.scalars(select(Faculty))}
    new, errors = [], []
    for i, row in enumerate(wb.active.iter_rows(values_only=True), start=1):
        if i == 1 or not row or not any(row):
            continue
        row = list(row) + [None] * 6
        name, kind = str(row[0] or "").strip(), str(row[1] or "").strip().lower()
        a, b = prof.parse_day(row[2]), prof.parse_day(row[3]) or prof.parse_day(row[2])
        fac = str(row[4] or "").strip()
        fid = F.get(fac.lower()) if fac else None
        if not name or kind not in ss.CAL_KINDS or not a or not b or b < a or (fac and not fid):
            errors.append(f"row {i}: " + ("name missing" if not name else f"type must be one of {', '.join(ss.CAL_KINDS)}"
                          if kind not in ss.CAL_KINDS else f"unknown faculty '{fac}'" if fac and not fid else "invalid dates"))
            continue
        new.append(CalendarEvent(name=name, kind=kind, start=a, end=b, faculty_id=fid, note=str(row[5]).strip() if row[5] else None))
    if errors:
        flash(request, f"Nothing imported - fix {len(errors)} row(s): " + "; ".join(errors[:6]), True)
        return go("/calendar")
    if replace:
        for e in db.scalars(select(CalendarEvent)):
            db.delete(e)
    db.add_all(new)
    audit(db, user, "import", "calendar", None, f"{len(new)} rows replace={bool(replace)}")
    db.commit()
    flash(request, f"Imported {len(new)} calendar entries")
    return go("/calendar")


# ---------------- search: find any teacher / student / class quickly ----------------
@app.get("/search")
def search(request: Request, q: str = "", user: User = Depends(need_user), db: Session = Depends(get_db)):
    q = q.strip()
    res = {"teachers": [], "students": [], "classes": []}
    if len(q) >= 2:
        like = f"%{q}%"
        res["teachers"] = db.scalars(select(Teacher).where(
            Teacher.name.ilike(like) | Teacher.name_km.ilike(like) | Teacher.teacher_code.ilike(like) | Teacher.phone.ilike(like)
            | Teacher.email.ilike(like))
            .order_by(Teacher.name).limit(50)).all()
        res["students"] = db.scalars(select(Student).where(
            Student.name.ilike(like) | Student.student_code.ilike(like) | Student.phone.ilike(like) | Student.parent_phone.ilike(like)
            | Student.email.ilike(like) | Student.parent_name.ilike(like))
            .order_by(Student.name).limit(100)).all()
        res["classes"] = db.scalars(select(ClassGroup).where(ClassGroup.name.ilike(like)).limit(30)).all()
    if len(res["teachers"]) == 1 and not res["students"] and not res["classes"]:
        return go(f"/teachers/{res['teachers'][0].id}")
    if len(res["students"]) == 1 and not res["teachers"] and not res["classes"]:
        return go(f"/students/{res['students'][0].id}")
    return render(request, "search.html", user, db, q=q, res=res)


# ---------------- schedule check: is every teacher / class schedule complete and correct? ----------------
@app.get("/timetable/check")
def timetable_check(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    have_t = {e.teacher_id for e in db.scalars(select(TimetableEntry))}
    have_c = {e.class_id for e in db.scalars(select(TimetableEntry))}
    per_t = dict(db.execute(select(TimetableEntry.teacher_id, func.count()).group_by(TimetableEntry.teacher_id)).all())
    teachers = db.scalars(select(Teacher).order_by(Teacher.faculty_id, Teacher.name)).all()
    classes = ro.active_classes(db)
    nstu = ro.active_counts(db)
    nreg = dict(db.execute(select(Student.class_id, func.count()).where(Student.registered_at.is_not(None))
                           .group_by(Student.class_id)).all())
    nlinked = dict(db.execute(select(Student.class_id, func.count()).where(Student.telegram_id.is_not(None))
                              .group_by(Student.class_id)).all())
    return render(request, "timetable_check.html", user, db, conflicts=sv.conflicts(db),
                  no_sched_t=[t for t in teachers if t.id not in have_t], no_sched_c=[c for c in classes if c.id not in have_c],
                  not_linked=[t for t in teachers if not t.telegram_id and t.id in have_t],
                  teachers=teachers, per_t=per_t, classes=classes, nstu=nstu, nreg=nreg, nlinked=nlinked,
                  no_calendar=not db.scalar(select(CalendarEvent).where(CalendarEvent.kind == "semester").limit(1)))


# ---------------- daily report ----------------
@app.get("/reports/daily")
def daily_page(request: Request, day: str = "", user: User = Depends(need_user), db: Session = Depends(get_db)):
    d = prof.parse_day(day) or ss.now_local().date()
    return render(request, "daily.html", user, db, s=rd.summary(db, d), day=d, rules=cfgs.get_rules(db),
                  admins=tgs.admin_chat_ids(db))


@app.get("/reports/daily.xlsx")
def daily_xlsx(day: str = "", user: User = Depends(need_user), db: Session = Depends(get_db)):
    d = prof.parse_day(day) or ss.now_local().date()
    return xlsx(rd.xlsx(rd.summary(db, d)), f"daily_report_{d}.xlsx")


@app.post("/reports/daily/send")
def daily_send(request: Request, day: str = Form(""), user: User = Depends(need_user), db: Session = Depends(get_db)):
    d = prof.parse_day(day) or ss.now_local().date()
    res = rd.send(db, d)
    ok = [r for r in res if r[1]]
    audit(db, user, "send_report", "telegram", None, f"daily {d}: {len(ok)}/{len(res)} ok")
    db.commit()
    if ok and len(ok) == len(res):
        flash(request, "Daily report sent to " + ", ".join(r[0] for r in ok))
    else:
        flash(request, "Telegram: " + "; ".join(f"{r[0]}: {r[2]}" for r in res if not r[1]), True)
    return go(f"/reports/daily?day={d}")


@app.post("/reports/daily/settings")
def daily_settings(request: Request, on: str = Form(""), hour: int = Form(18), user: User = Depends(need_user),
                   db: Session = Depends(get_db)):
    cfgs.set_value(db, "report_daily", 1 if on else 0)
    cfgs.set_value(db, "report_daily_hour", max(0, min(hour, 23)))
    audit(db, user, "update", "settings", None, f"daily report on={bool(on)} hour={hour}")
    db.commit()
    flash(request, "Daily report settings saved")
    return go("/reports/daily")


# ---------------- first-use guide ----------------
@app.get("/setup")
def setup_page(request: Request, step: str = "", user: User = Depends(need_user), db: Session = Depends(get_db)):
    request.session["guide_seen"] = 1
    steps = guide.steps(db, user, bot_status(db)["online"])
    keys = [s["key"] for s in steps]
    if step not in keys:  # first step that is not done yet
        step = next((s["key"] for s in steps if not s["done"]), keys[0])
    i = keys.index(step)
    return render(request, "setup.html", user, db, steps=steps, cur=steps[i], i=i,
                  prev=keys[i - 1] if i else None, next=keys[i + 1] if i + 1 < len(keys) else None,
                  n_done=sum(s["done"] for s in steps), finished=guide.is_done(db))


@app.post("/setup/confirm")
def setup_confirm(request: Request, key: str = Form(), go_to: str = Form(""), undo: str = Form(""),
                  user: User = Depends(need_user), db: Session = Depends(get_db)):
    guide.confirm(db, key, not undo)
    return go(f"/setup?step={go_to or key}")


@app.post("/setup/finish")
def setup_finish(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    guide.finish(db)
    audit(db, user, "finish", "setup_guide", None, "")
    db.commit()
    flash(request, "Setup guide closed - run it again any time from Settings → About & Updates")
    return go("/")


@app.post("/setup/restart")
def setup_restart(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    guide.restart(db)
    return go("/setup?step=welcome")


@app.post("/setup/demo/delete")
def setup_demo_delete(request: Request, user: User = Depends(need_user), db: Session = Depends(get_db)):
    bk = backup.backup_now(int(cfgs.get_text(db, "backup_keep", "30") or 30))
    n = guide.delete_demo(db)
    audit(db, user, "delete", "demo_data", None, f"{n} backup={bk}")
    db.commit()
    flash(request, f"Demo data removed: {n['teachers']} teachers, {n['classes']} classes, {n['subjects']} subjects"
                   + (f" (backup {os.path.basename(bk)})" if bk else ""))
    return go("/setup?step=demo")


# ---------------- test mode ----------------
@app.post("/settings/test")
def test_mode_save(request: Request, action: str = Form(), hours: float = Form(2), anywhere: str = Form(""),
                   back: str = Form("/settings#test"), user: User = Depends(need_user), db: Session = Depends(get_db)):
    if action == "on":
        u = testmode.enable(db, hours, bool(anywhere))
        msg = f"Test mode ON until {u:%d %b %H:%M}" + (" (check-in from anywhere)" if anywhere else "")
    elif action == "purge":
        msg = f"Deleted {testmode.purge(db)} test record(s)"
    else:
        testmode.disable(db)
        msg = "Test mode OFF - normal rules apply again"
    audit(db, user, "test_mode", "settings", None, msg)
    db.commit()
    flash(request, msg)
    return go(back if back.startswith("/") and not back.startswith("//") else "/settings#test")
