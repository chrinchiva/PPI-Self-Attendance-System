"""Send files/messages to admins through the Bot API (works from the web process or the bot process)."""
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import config
from ..models import Teacher


def admin_chat_ids(db: Session) -> list[tuple[str, int]]:
    rows = db.scalars(select(Teacher).where(Teacher.role.in_(["admin", "superadmin"]), Teacher.telegram_id.is_not(None),
                                            Teacher.status == "approved")).all()
    return [(t.name, t.telegram_id) for t in rows]


def send_document(chat_id: int, data: bytes, filename: str, caption: str = "", token: str | None = None,
                  timeout: float = 60.0) -> tuple[bool, str]:
    token = token or config.bot_token
    if not token:
        return False, "No bot token set (Settings -> About & Updates)."
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendDocument", timeout=timeout,
                       data={"chat_id": str(chat_id), "caption": caption[:1000]},
                       files={"document": (filename, data, "application/octet-stream")})
    except httpx.HTTPError as e:
        return False, f"network error ({e.__class__.__name__})"
    if r.status_code == 200 and r.json().get("ok"):
        return True, "sent"
    try:
        return False, r.json().get("description", f"HTTP {r.status_code}")
    except ValueError:
        return False, f"HTTP {r.status_code}"


def send_message(chat_id: int, text: str, token: str | None = None, html: bool = False, timeout: float = 20.0) -> tuple[bool, str]:
    token = token or config.bot_token
    if not token:
        return False, "No bot token set (Settings -> About & Updates)."
    data = {"chat_id": str(chat_id), "text": text[:4096]}
    if html:
        data["parse_mode"] = "HTML"
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=timeout, data=data)
    except httpx.HTTPError as e:
        return False, f"network error ({e.__class__.__name__})"
    try:
        j = r.json()
    except ValueError:
        return False, f"HTTP {r.status_code}"
    return (True, "sent") if r.status_code == 200 and j.get("ok") else (False, j.get("description", f"HTTP {r.status_code}"))


def send_to_admins(db: Session, files: list[tuple[str, bytes]], caption: str) -> list[tuple[str, bool, str]]:
    """files = [(filename, bytes)]; returns [(admin name, ok, message)]."""
    admins = admin_chat_ids(db)
    out = []
    if not admins:
        return [("(no admin)", False, "No approved admin has linked Telegram yet. Make a teacher an admin and let them join the bot.")]
    for name, cid in admins:
        for i, (fn, data) in enumerate(files):
            ok, msg = send_document(cid, data, fn, caption if i == 0 else "")
            out.append((name, ok, msg))
            if not ok:
                break
    return out
