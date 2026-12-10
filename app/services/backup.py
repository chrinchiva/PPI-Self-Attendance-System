"""Local backup: consistent SQLite snapshot + zip, keep last N. (Google Drive / Synology adapters come in M4.)"""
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


def backup_now(keep: int = 30) -> str | None:
    path = _db_path()
    if not path or not os.path.exists(path):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    snap = f"{BACKUP_DIR}/snap_{stamp}.db"
    src, dst = sqlite3.connect(path), sqlite3.connect(snap)
    with dst:
        src.backup(dst)  # safe while the app is running
    src.close(); dst.close()
    out = f"{BACKUP_DIR}/ppi_{stamp}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(snap, "ppi_attendance.db")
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
