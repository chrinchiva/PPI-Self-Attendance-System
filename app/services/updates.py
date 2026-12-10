"""Check GitHub Releases for a newer version. Read-only: it never downloads or runs anything by itself."""
import json
import re
import threading
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session

from ..version import VERSION, REPO
from . import settings as cfgs

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_lock = threading.Lock()


def parse(v: str) -> tuple:
    nums = re.findall(r"\d+", (v or "").split("-")[0])
    return tuple(int(n) for n in nums[:4]) or (0,)


def get_repo(db: Session) -> str:
    return cfgs.get_text(db, "github_repo", "") or REPO


def fetch(repo: str, current: str = VERSION, timeout: float = 8.0) -> dict:
    out = {"ok": False, "current": current, "repo": repo, "checked_at": datetime.now(timezone.utc).isoformat()}
    if not REPO_RE.match(repo or ""):
        out["error"] = "Set the GitHub repository as owner/name first."
        return out
    try:
        r = httpx.get(f"https://api.github.com/repos/{repo}/releases/latest", timeout=timeout, follow_redirects=True,
                      headers={"Accept": "application/vnd.github+json", "User-Agent": "PPI-Attendance-updater"})
    except httpx.HTTPError as e:
        out["error"] = f"No internet or GitHub unreachable ({e.__class__.__name__})."
        return out
    if r.status_code == 404:
        out["error"] = "No release found. Check the repository name, or publish the first release (tag v1.0.0...)."
        return out
    if r.status_code != 200:
        out["error"] = f"GitHub answered {r.status_code}."
        return out
    j = r.json()
    tag = j.get("tag_name", "")
    asset = next((a for a in j.get("assets", []) if a.get("name", "").lower().endswith(".exe")), None)
    out.update(ok=True, latest=tag.lstrip("vV"), newer=parse(tag) > parse(current), page=j.get("html_url", ""),
               notes=(j.get("body") or "")[:1500], published=(j.get("published_at") or "")[:10],
               asset_name=asset["name"] if asset else "", asset_url=asset["browser_download_url"] if asset else "",
               asset_mb=round(asset["size"] / 1048576, 1) if asset else 0)
    return out


def check_and_store(db: Session) -> dict:
    res = fetch(get_repo(db))
    cfgs.set_text(db, "update_cache", json.dumps(res))
    return res


def cached(db: Session) -> dict:
    try:
        return json.loads(cfgs.get_text(db, "update_cache", "") or "{}")
    except ValueError:
        return {}


def due(db: Session, hours: int = 12) -> bool:
    if cfgs.get_text(db, "update_auto", "1") != "1" or not get_repo(db):
        return False
    c = cached(db)
    try:
        last = datetime.fromisoformat(c["checked_at"])
    except (KeyError, ValueError):
        return True
    return datetime.now(timezone.utc) - last > timedelta(hours=hours)


def background_check(session_factory) -> None:
    """Fire-and-forget; at most one at a time."""
    if not _lock.acquire(blocking=False):
        return

    def work():
        try:
            with session_factory() as db:
                check_and_store(db)
        except Exception:
            pass
        finally:
            _lock.release()
    threading.Thread(target=work, daemon=True).start()
