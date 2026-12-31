"""Restore a backup zip (made by backup.py) while the app keeps running.

The zip is unpacked and checked in a temporary folder and upgraded there to the current version. Only then is it copied
into the live database with SQLite's backup API: one transaction, so it is replaced completely or not at all."""
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..db import Base, init_db, make_engine
from ..models import Outbox, User
from . import backup, profiles

MAX_ZIP = 500_000_000
MAX_UNPACKED = 2_000_000_000
KEEP_UPLOADS = 5
DB_NAME = "ppi_attendance.db"
COUNTS = (("Teachers", "teachers"), ("Students", "students"), ("Classes", "classes"), ("Subjects", "subjects"),
          ("Timetable entries", "timetable"), ("Teacher attendance", "teacher_attendance"))
_lock = threading.Lock()


class BadBackup(Exception):
    """The message is shown to the user."""


def _counts(con: sqlite3.Connection) -> dict:
    have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return {label: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] if t in have else 0 for label, t in COUNTS}


def live_counts(live: str) -> dict:
    con = sqlite3.connect(live)
    try:
        return _counts(con)
    finally:
        con.close()


def _check_db(path: Path) -> dict:
    con = sqlite3.connect(path)
    try:
        if con.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise BadBackup("The database inside this backup is damaged. Try an older backup.")
        types = {r[0] for r in con.execute("SELECT DISTINCT type FROM sqlite_master")}
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"users", "teachers", "classes", "settings"} <= tables or types - {"table", "index"}:
            raise BadBackup("This is not a PPI Attendance backup.")
        for t in tables & set(Base.metadata.tables):
            if {r[1] for r in con.execute(f'PRAGMA table_info("{t}")')} - set(Base.metadata.tables[t].columns.keys()):
                raise BadBackup("This backup was made by a newer version. Update PPI Attendance first, then restore it.")
        users = [r[0] for r in con.execute("SELECT username FROM users WHERE active=1 ORDER BY id")]
        if not users:
            raise BadBackup("This backup has no dashboard login, so nobody could sign in after restoring it.")
        return {"counts": _counts(con), "users": users}
    except sqlite3.DatabaseError:
        raise BadBackup("The database inside this backup cannot be read.") from None
    finally:
        con.close()


@contextmanager
def _unpacked(zip_path: str):
    """Yields (folder, info). Only the database and photos with names this app creates are taken out."""
    with tempfile.TemporaryDirectory(prefix="ppi_restore_", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        (root / "photos").mkdir()
        n = 0
        try:
            with zipfile.ZipFile(zip_path) as z:
                items = z.infolist()
                if DB_NAME not in z.namelist():
                    raise BadBackup(f"This is not a PPI Attendance backup ({DB_NAME} is not in the zip).")
                if sum(i.file_size for i in items) > MAX_UNPACKED:
                    raise BadBackup("This backup is too large.")
                for i in items:
                    folder, _, name = i.filename.rpartition("/")
                    if i.filename == DB_NAME:
                        dest = root / DB_NAME
                    elif folder == "photos" and profiles._NAME_RE.match(name):
                        dest = root / "photos" / name
                        n += 1
                    else:
                        continue
                    with z.open(i) as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError) as e:
            raise BadBackup(f"This zip file cannot be opened ({e.__class__.__name__}).") from None
        info = _check_db(root / DB_NAME)
        info["photos"] = n
        yield root, info


def inspect_zip(zip_path: str) -> dict:
    """{counts, users, photos}; raises BadBackup."""
    with _unpacked(zip_path) as (_, info):
        return info


def store_upload(fileobj) -> str:
    """Checks an uploaded zip and adds it to the backup list. Returns its name there."""
    os.makedirs(backup.BACKUP_DIR, exist_ok=True)
    name = f"uploaded_{datetime.now():%Y%m%d_%H%M%S_%f}.zip"
    path = os.path.join(backup.BACKUP_DIR, name)
    part, size = path + ".part", 0
    try:
        with open(part, "wb") as out:
            while chunk := fileobj.read(1 << 20):
                size += len(chunk)
                if size > MAX_ZIP:
                    raise BadBackup("This file is too large.")
                out.write(chunk)
        inspect_zip(part)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)
    for old in sorted(f for f in os.listdir(backup.BACKUP_DIR) if f.startswith("uploaded_") and f.endswith(".zip"))[:-KEEP_UPLOADS]:
        os.remove(os.path.join(backup.BACKUP_DIR, old))
    return name


def _upgrade(path: Path, keep_login: tuple[str, str] | None) -> None:
    """Bring the unpacked database to the current version, before it goes live."""
    from ..seed import seed
    eng = make_engine(f"sqlite:///{path.as_posix()}")
    try:
        init_db(eng)
        with sessionmaker(bind=eng, expire_on_commit=False)() as db:
            seed(db)
            for m in db.scalars(select(Outbox).where(Outbox.status == "queued")):  # never send old messages again
                m.status, m.error = "failed", "cancelled: backup restored"
            if keep_login:
                u = db.scalar(select(User).where(User.username == keep_login[0]))
                if not u:
                    u = User(username=keep_login[0], role="superadmin")
                    db.add(u)
                u.password_hash, u.active = keep_login[1], True
            db.commit()
    finally:
        eng.dispose()


def _copy_into(src_path: Path, live: str, timeout: float = 30) -> None:
    src, dst = sqlite3.connect(src_path), sqlite3.connect(live, timeout=1)
    end = time.monotonic() + timeout

    def tick(status, remaining, total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > end:
            raise BadBackup("The database is busy. Nothing was changed - try again in a minute.")
    try:
        src.backup(dst, progress=tick, sleep=0.1)
    except sqlite3.Error as e:
        raise BadBackup(f"The database could not be replaced ({e}). Nothing was changed.") from None
    finally:
        src.close()
        dst.close()


def restore(zip_path: str, live: str, keep_login: tuple[str, str] | None = None) -> dict:
    """Replace the live database and photos. A backup of the current data is made first (info["safety"])."""
    if not _lock.acquire(blocking=False):
        raise BadBackup("Another restore is still running.")
    try:
        with _unpacked(zip_path) as (root, info):
            _upgrade(root / DB_NAME, keep_login)
            safety = backup.backup_now(keep=100_000, path=live)  # keep everything: never rotate a backup away now
            if not safety:
                raise BadBackup("The current data could not be backed up first, so nothing was changed.")
            _copy_into(root / DB_NAME, live)
            info["safety"], info["photo_errors"] = os.path.basename(safety), 0
            profiles.PHOTO_DIR.mkdir(parents=True, exist_ok=True)
            for f in (root / "photos").iterdir():
                try:
                    shutil.copy2(f, profiles.PHOTO_DIR / f.name)
                except OSError:
                    info["photo_errors"] += 1
            return info
    finally:
        _lock.release()


def live_path(db: Session) -> str | None:
    """File of the database this session uses; None if it is not SQLite."""
    url = db.get_bind().engine.url
    return url.database if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:") else None
