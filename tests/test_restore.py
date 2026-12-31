"""Restore old data: from the list or an uploaded zip; all or nothing."""
import io
import os
import sqlite3
import zipfile

import pytest
from sqlalchemy import select

from app.models import AuditLog, Outbox, Teacher, User
from app.services import backup, profiles, restore, sessions as ss
from app.web.security import hash_password
from tests.test_web import client  # noqa: F401  (fixture)

PHOTO = "teacher_1_abcdefgh.jpg"


@pytest.fixture()
def app(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(profiles, "PHOTO_DIR", tmp_path / "photos")
    monkeypatch.setattr(backup.paths, "DATA_DIR", tmp_path)
    (tmp_path / "photos").mkdir()
    (tmp_path / "photos" / PHOTO).write_bytes(b"\xff\xd8\xffold")
    with client.S() as db:
        client.live = restore.live_path(db)
    return client


def rename(app, name):
    with app.S() as db:
        db.get(Teacher, 1).name = name
        db.commit()


def teacher(app):
    with app.S() as db:
        return db.get(Teacher, 1).name


def make(app):
    return os.path.basename(backup.backup_now(path=app.live))


def run(app, name, **kw):
    return app.post(f"/settings/backup/restore/{name}", data={"password": "ChangeMe123", "sure": "1", **kw})


def test_restore_from_list_and_undo(app):
    rename(app, "Old Name")
    with app.S() as db:
        db.add(Outbox(chat_id=1, text="old", created_at=ss.now_local(), status="queued")); db.commit()
    name = make(app)
    rename(app, "New Name")
    (profiles.PHOTO_DIR / PHOTO).write_bytes(b"\xff\xd8\xffnew")
    assert f"/settings/backup/restore/{name}" in app.get("/settings").text
    page = app.get(f"/settings/backup/restore/{name}")
    assert page.status_code == 200 and "admin" in page.text and teacher(app) == "New Name"
    r = run(app, name)
    assert r.headers["location"] == "/login" and teacher(app) == "Old Name"
    assert (profiles.PHOTO_DIR / PHOTO).read_bytes().endswith(b"old")
    assert app.get("/teachers").headers["location"] == "/login"                    # signed out
    with app.S() as db:
        assert db.scalar(select(Outbox)).status == "failed"                         # old messages are not sent again
        assert db.scalar(select(AuditLog).where(AuditLog.action == "restore"))
    safety = [b[0] for b in backup.list_backups() if b[0] != name]
    assert len(safety) == 1
    app.post("/login", data={"username": "admin", "password": "ChangeMe123"})
    run(app, safety[0])
    assert teacher(app) == "New Name"                                               # and back again


def test_upload_zip_then_confirm(app):
    rename(app, "From old PC")
    name = make(app)
    data = open(os.path.join(backup.BACKUP_DIR, name), "rb").read()
    os.remove(os.path.join(backup.BACKUP_DIR, name))
    rename(app, "Fresh install")
    r = app.post("/settings/backup/upload", files={"file": ("x.zip", data, "application/zip")})
    url = r.headers["location"]
    assert "/restore/uploaded_" in url and teacher(app) == "Fresh install"          # nothing changed before confirming
    assert app.get(url).status_code == 200
    run(app, url.rsplit("/", 1)[1])
    assert teacher(app) == "From old PC"


def test_needs_password_and_tick(app):
    name = make(app)
    rename(app, "Keep")
    app.post(f"/settings/backup/restore/{name}", data={"password": "wrong", "sure": "1"})
    app.post(f"/settings/backup/restore/{name}", data={"password": "ChangeMe123"})
    assert teacher(app) == "Keep"
    assert app.get("/settings/backup/restore/nope.zip").headers["location"] == "/settings#backup"


def test_keep_current_login(app):
    with app.S() as db:
        db.scalar(select(User)).password_hash = hash_password("ForgottenOne1"); db.commit()
    name = make(app)
    with app.S() as db:
        db.scalar(select(User)).password_hash = hash_password("ChangeMe123"); db.commit()
    run(app, name, keep_login="1")
    app.post("/login", data={"username": "admin", "password": "ChangeMe123"})
    assert app.get("/teachers").status_code == 200


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


def changed_db(app, tmp_path, sql):
    p = tmp_path / "changed.db"
    src, dst = sqlite3.connect(app.live), sqlite3.connect(p)
    src.backup(dst); dst.executescript(sql); dst.commit(); src.close(); dst.close()
    return p.read_bytes()


def test_bad_files_change_nothing(app, tmp_path):
    rename(app, "Safe")
    bad = [b"not a zip", zipped({"a.txt": "x"}), zipped({restore.DB_NAME: b"garbage" * 500}),
           zipped({restore.DB_NAME: changed_db(app, tmp_path, "ALTER TABLE teachers ADD COLUMN from_future TEXT")}),
           zipped({restore.DB_NAME: changed_db(app, tmp_path, "UPDATE users SET active=0")})]
    for data in bad:
        r = app.post("/settings/backup/upload", files={"file": ("x.zip", data, "application/zip")})
        assert r.headers["location"] == "/settings#backup"
    assert teacher(app) == "Safe" and backup.list_backups() == []
    assert not [f for f in os.listdir(backup.BACKUP_DIR) if f.endswith(".part")]


def test_only_known_photo_names_are_unpacked(app, tmp_path):
    db = open(os.path.join(backup.BACKUP_DIR, make(app)), "rb").read()
    raw = zipfile.ZipFile(io.BytesIO(db)).read(restore.DB_NAME)
    p = tmp_path / "evil.zip"
    p.write_bytes(zipped({restore.DB_NAME: raw, "../evil.txt": "x", "photos/../../evil.txt": "x", "photos/run.exe": "x",
                          "photos/student_2_abcdefgh.png": "x"}))
    assert restore.restore(str(p), app.live)["photos"] == 1
    assert sorted(f.name for f in profiles.PHOTO_DIR.iterdir()) == ["student_2_abcdefgh.png", PHOTO]


def test_older_backup_is_upgraded(app, tmp_path):
    p = tmp_path / "old.zip"
    p.write_bytes(zipped({restore.DB_NAME: changed_db(app, tmp_path, "ALTER TABLE info_fixes DROP COLUMN reply; DROP TABLE outbox")}))
    restore.restore(str(p), app.live)
    con = sqlite3.connect(app.live)
    assert "reply" in [r[1] for r in con.execute("PRAGMA table_info(info_fixes)")]
    assert con.execute("SELECT count(*) FROM outbox").fetchone()[0] == 0
    con.close()


def test_busy_database_is_left_alone(app, tmp_path):
    rename(app, "Before")
    name = make(app)
    rename(app, "Now")
    con = sqlite3.connect(app.live, isolation_level=None)
    con.execute("BEGIN IMMEDIATE")
    src = tmp_path / "s.db"
    src.write_bytes(zipfile.ZipFile(os.path.join(backup.BACKUP_DIR, name)).read(restore.DB_NAME))
    with pytest.raises(restore.BadBackup, match="busy|Nothing was changed"):
        restore._copy_into(src, app.live, timeout=0.5)
    con.execute("ROLLBACK"); con.close()
    assert teacher(app) == "Now"
