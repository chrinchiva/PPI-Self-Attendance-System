"""Teacher / student profiles: photos (data/photos) and the fields a registration needs."""
import re
import secrets
from datetime import date, datetime
from pathlib import Path

from .. import paths

PHOTO_DIR: Path = paths.DATA_DIR / "photos"
MAX_PHOTO = 3_000_000
GENDERS = {"male": ("Male", "ប្រុស"), "female": ("Female", "ស្រី"), "other": ("Other", "ផ្សេងៗ")}
_NAME_RE = re.compile(r"^(teacher|student)_\d+_[A-Za-z0-9_-]+\.(png|jpg|webp)$")
MEDIA = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}


def image_ext(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def save_photo(kind: str, oid: int, data: bytes, old: str | None = None) -> str:
    """Store an uploaded photo; returns the new file name. Raises ValueError for non-images / too large files."""
    ext = image_ext(data)
    if not ext:
        raise ValueError("Photo must be a JPG, PNG or WEBP image")
    if len(data) > MAX_PHOTO:
        raise ValueError("Photo is larger than 3 MB")
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{kind}_{oid}_{secrets.token_urlsafe(6)}.{ext}"  # random part: browsers never show a cached old photo
    (PHOTO_DIR / name).write_bytes(data)
    delete_photo(old)
    return name


def photo_file(name: str | None) -> Path | None:
    """Path of a stored photo, only for names this module created (no path traversal)."""
    if not name or not _NAME_RE.match(name):
        return None
    f = PHOTO_DIR / name
    return f if f.exists() else None


def delete_photo(name: str | None) -> None:
    f = photo_file(name)
    if f:
        try:
            f.unlink()
        except OSError:
            pass


def parse_day(v) -> date | None:
    """Accepts 2004-05-31, 31/05/2004, 31-05-2004, 31.05.2004 and Excel dates. None when empty/invalid."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            d = datetime.strptime(s, fmt).date()
        except ValueError:
            continue
        return d if 1900 <= d.year <= 2100 else None
    return None


def gender(v) -> str | None:
    s = str(v or "").strip().lower()
    if s in ("m", "male", "boy", "ប្រុស"):
        return "male"
    if s in ("f", "female", "girl", "ស្រី"):
        return "female"
    if s in ("o", "other", "ផ្សេងៗ"):
        return "other"
    return None


STUDENT_REQUIRED = ("gender", "dob", "phone", "parent_phone", "photo")


def student_missing(st) -> list[str]:
    """Fields a complete student registration still needs."""
    return [k for k in STUDENT_REQUIRED if not getattr(st, k)]
