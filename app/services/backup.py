"""Local backup: consistent SQLite snapshot + profile photos in one zip, keep last N; optional copies to a folder / WebDAV.

Zip layout: ppi_attendance.db, photos/<file>. restore.py puts it back."""
import os
import sqlite3
import zipfile
from datetime import datetime
from ..config import config

from .. import paths
BACKUP_DIR = str(paths.DATA_DIR / "backups")


def _db_path() -> str | None:
    u = config.database_url
    return u.replace("sqlite:///", "") if u.startswith("sqlite") else None


def backup_now(keep: int = 30, path: str | None = None) -> str | None:
    path = path or _db_path()
    if not path or not os.path.exists(path):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if os.path.exists(f"{BACKUP_DIR}/ppi_{stamp}.zip"):  # two in one second: never overwrite
        stamp += datetime.now().strftime("_%f")
    snap = f"{BACKUP_DIR}/snap_{stamp}.db"
    src, dst = sqlite3.connect(path), sqlite3.connect(snap)
    with dst:
        src.backup(dst)  # safe while the app is running
    src.close(); dst.close()
    out = f"{BACKUP_DIR}/ppi_{stamp}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(snap, "ppi_attendance.db")
        photos = paths.DATA_DIR / "photos"  # teacher + student profile photos (v3.4)
        if photos.is_dir():
            for f in sorted(photos.iterdir()):
                if f.is_file():
                    z.write(f, f"photos/{f.name}", compress_type=zipfile.ZIP_STORED)  # JPG/PNG are already compressed
    os.remove(snap)
    files = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("ppi_") and f.endswith(".zip"))
    for old in files[:-keep]:
        os.remove(os.path.join(BACKUP_DIR, old))
    return out


def list_backups() -> list[tuple[str, int, str]]:
    if not os.path.isdir(BACKUP_DIR):
        return []
    rows = []
    for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
        if f.endswith(".zip"):
            p = os.path.join(BACKUP_DIR, f)
            rows.append((f, os.path.getsize(p), datetime.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M")))
    return rows


# ---------------------------------------------------------------- extra destinations (NAS / Google Drive folder / WebDAV)
import shutil
import httpx
from sqlalchemy.orm import Session
from . import settings as cfgs


def dest_cfg(db: Session) -> dict:
    g = lambda k, d="": cfgs.get_text(db, k, d)
    return {"folder_on": g("backup_folder_on") == "1", "folder": g("backup_folder"),
            "dav_on": g("backup_webdav_on") == "1", "dav_url": g("backup_webdav_url"), "dav_user": g("backup_webdav_user"),
            "dav_pass_set": bool(os.getenv("WEBDAV_PASSWORD")), "keep": g("backup_keep", "30")}


def _push_folder(src: str, folder: str, keep: int) -> tuple[bool, str]:
    if not folder:
        return False, "no folder set"
    if folder.lower().startswith(("http://", "https://")):
        return False, ("this is a web link, not a folder on the computer. Install 'Google Drive for desktop' and use its folder, "
                       "e.g.  G:\\My Drive\\PPI-Backups")
    try:
        os.makedirs(folder, exist_ok=True)
        shutil.copy2(src, os.path.join(folder, os.path.basename(src)))
        files = sorted(f for f in os.listdir(folder) if f.startswith("ppi_") and f.endswith(".zip"))
        for old in files[:-keep]:
            os.remove(os.path.join(folder, old))
    except OSError as e:
        return False, f"{e.__class__.__name__}: {e.strerror or e}"
    return True, f"copied to {folder}"


DAV_HELP = {401: "wrong user or password", 403: "this user may not write there (check the folder and WebDAV permission)",
            404: "folder not found - check the path in the URL", 405: "this address is not a WebDAV folder",
            409: "folder not found - create it on the NAS first", 413: "the server refuses files this large",
            507: "the NAS is full"}


def share_link(url: str) -> bool:
    """Synology share / QuickConnect links are web pages for a browser: they can never receive a backup."""
    u = httpx.URL(url)
    return u.host in ("gofile.me", "quickconnect.to") or u.host.endswith((".gofile.me", ".quickconnect.to")) \
        or u.path.startswith("/sharing/")


def _push_webdav(src: str, url: str, user: str, verify: bool = False) -> tuple[bool, str]:
    """verify: read the file back and compare (used by the test button)."""
    if not url.startswith(("http://", "https://")):
        return False, "WebDAV URL must start with http:// or https://"
    auth = (user, os.getenv("WEBDAV_PASSWORD", ""))
    try:
        if share_link(url):  # checked first, so the password is never sent there
            return False, ("this is a share / QuickConnect link (a web page), not a WebDAV address. Use "
                           "http://NAS-IP:5005/folder  or  https://name.synology.me:5006/folder")
        target = url.rstrip("/") + "/" + os.path.basename(src)
        with open(src, "rb") as f:
            data = f.read()
        r = httpx.put(target, content=data, auth=auth, timeout=120)
        if r.is_redirect:
            return False, "the server redirects to another address - enter the final WebDAV address"
        if r.status_code not in (200, 201, 204):
            return False, f"server answered {r.status_code}" + (f": {DAV_HELP[r.status_code]}" if r.status_code in DAV_HELP else "")
        if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
            return False, "the server answered with a web page, so nothing was saved - this is not a WebDAV address"
        if verify:
            back = httpx.get(target, auth=auth, timeout=30)
            if back.status_code != 200 or back.content != data:
                return False, "the server accepted the file but it could not be read back"
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        return False, f"network error ({e.__class__.__name__})"
    return True, "uploaded"


def push_all(db: Session, src: str, verify: bool = False) -> list[tuple[str, bool, str]]:
    """Copy a finished backup zip to every enabled extra destination. Never raises."""
    c, out = dest_cfg(db), []
    try:
        keep = max(1, int(c["keep"]))
    except ValueError:
        keep = 30
    if c["folder_on"]:
        out.append(("Folder / NAS / Google Drive", *_push_folder(src, c["folder"], keep)))
    if c["dav_on"]:
        out.append(("WebDAV (Synology)", *_push_webdav(src, c["dav_url"], c["dav_user"], verify)))
    return out


def backup_and_push(db: Session) -> tuple[str | None, list[tuple[str, bool, str]]]:
    out = backup_now(max(1, int(dest_cfg(db)["keep"])) if dest_cfg(db)["keep"].isdigit() else 30)
    return out, (push_all(db, out) if out else [])


def test_destinations(db: Session) -> list[tuple[str, bool, str]]:
    """Writes a tiny test file to each enabled destination."""
    import shutil
    import tempfile
    work = tempfile.mkdtemp(prefix="ppi-test-")  # own folder: two tests at the same moment do not disturb each other
    tmp = os.path.join(work, "ppi-connection-test.zip")  # no "ppi_" prefix: never touched by retention
    with zipfile.ZipFile(tmp, "w") as z:
        z.writestr("test.txt", "PPI Attendance destination test")
    res = push_all(db, tmp, verify=True)
    c = dest_cfg(db)
    try:  # clean up the test file again (best effort)
        if c["folder_on"] and c["folder"]:
            os.remove(os.path.join(c["folder"], os.path.basename(tmp)))
        if c["dav_on"] and c["dav_url"] and not share_link(c["dav_url"]):
            httpx.delete(c["dav_url"].rstrip("/") + "/" + os.path.basename(tmp), auth=(c["dav_user"], os.getenv("WEBDAV_PASSWORD", "")), timeout=20)
    except Exception:
        pass
    shutil.rmtree(work, ignore_errors=True)
    return res or [("(none)", False, "No extra destination is enabled")]
