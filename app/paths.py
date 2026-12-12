"""Where files live. Installed (.exe): per-user %LOCALAPPDATA%\\PPI-Attendance (survives upgrades/uninstall).
Source run: the current folder, as before."""
import os
import secrets
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
APP_NAME = "PPI-Attendance"
HEADLESS = os.getenv("PPI_HEADLESS") == "1"  # running on a NAS / server (Docker or script), not as a desktop app


def _root() -> Path:
    env = os.getenv("PPI_HOME")
    if env:
        return Path(env)
    if FROZEN:
        base = os.getenv("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
        return Path(base) / APP_NAME
    return Path.cwd()


DATA_ROOT: Path = _root()
DATA_DIR: Path = DATA_ROOT / "data"
ENV_FILE: Path = DATA_ROOT / ".env"
BRAND_DIR: Path = DATA_DIR / "brand"

_ENV_TEMPLATE = """# PPI Attendance settings (edit, then restart the app)
BOT_TOKEN=
TIMEZONE=Asia/Phnom_Penh
CAMPUS_NAME=PPI Main Campus
CAMPUS_LAT=11.5564
CAMPUS_LNG=104.9282
CAMPUS_RADIUS_M=150
ADMIN_USER=admin
ADMIN_PASSWORD=ChangeMe123
SECRET_KEY={secret}
"""


def ensure_home() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if (FROZEN or os.getenv("PPI_HOME")) and not ENV_FILE.exists():
        ENV_FILE.write_text(_ENV_TEMPLATE.format(secret=secrets.token_urlsafe(32)), encoding="utf-8")


def write_env(key: str, value: str) -> None:
    """Set KEY=value in the .env file (create it if needed), keeping other lines."""
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    out, done = [], False
    for ln in lines:
        if ln.split("=", 1)[0].strip() == key:
            out.append(f"{key}={value}")
            done = True
        else:
            out.append(ln)
    if not done:
        out.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.environ[key] = value


def resource(*parts: str) -> Path:
    """Read-only bundled files (templates/static); works both from source and PyInstaller."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base.joinpath(*parts)
