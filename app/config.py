"""Central configuration loaded from .env (all values overridable in DB Settings later)."""
import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from . import paths

paths.ensure_home()
load_dotenv(paths.ENV_FILE if paths.ENV_FILE.exists() else None)


@dataclass(frozen=True)
class Config:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///" + (paths.DATA_DIR / "ppi_attendance.db").as_posix())
    timezone: str = os.getenv("TIMEZONE", "Asia/Phnom_Penh")
    campus_name: str = os.getenv("CAMPUS_NAME", "PPI Main Campus")
    campus_lat: float = float(os.getenv("CAMPUS_LAT", "11.5564"))
    campus_lng: float = float(os.getenv("CAMPUS_LNG", "104.9282"))
    campus_radius_m: float = float(os.getenv("CAMPUS_RADIUS_M", "150"))
    location_max_age_sec: int = int(os.getenv("LOCATION_MAX_AGE_SEC", "120"))
    min_accuracy_m: float = float(os.getenv("MIN_ACCURACY_M", "100"))
    late_after_min: int = int(os.getenv("LATE_AFTER_MIN", "10"))
    early_end_min: int = int(os.getenv("EARLY_END_MIN", "15"))
    admin_user: str = os.getenv("ADMIN_USER", "admin")
    admin_password: str = os.getenv("ADMIN_PASSWORD", "ChangeMe123")
    secret_key: str = os.getenv("SECRET_KEY", "dev-secret-change-me")

    @property
    def bot_token(self) -> str:  # read live so the token can be set from the web UI without a restart
        return os.getenv("BOT_TOKEN", "").strip()

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


config = Config()
