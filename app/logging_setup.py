"""Rotating file log so the system can run for years without filling the disk."""
import logging
import os
import sys
from . import paths
from logging.handlers import RotatingFileHandler


def setup(name: str):
    LOGDIR = paths.DATA_DIR / "logs"
    os.makedirs(LOGDIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(str(LOGDIR / f"{name}.log"), maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stderr is not None:  # windowed .exe has no console
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
