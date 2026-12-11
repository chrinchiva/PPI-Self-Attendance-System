"""Version + GitHub repo. A release build overwrites app/_build.py (see .github/workflows/release.yml)."""
VERSION = "3.3.0"
REPO = ""  # "owner/repo"; can also be set in Settings -> About & System
try:
    from ._build import VERSION, REPO  # type: ignore  # noqa: F401,F811
except ImportError:
    pass
