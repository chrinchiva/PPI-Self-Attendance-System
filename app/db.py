"""Engine/session factory. SQLite (WAL) now; switch to PostgreSQL by changing DATABASE_URL only."""
import os
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from .config import config


class Base(DeclarativeBase):
    pass


def make_engine(url: str | None = None):
    url = url or config.database_url
    if url.startswith("sqlite"):
        path = url.replace("sqlite:///", "")
        if path and path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    engine = create_engine(url, future=True)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()
    return engine


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)


def ensure_columns(eng):
    """Tiny auto-migration: add columns that exist in the models but not yet in the DB (SQLite/Postgres).
    Lets you update the program without losing data. Only ADDs nullable/defaulted columns."""
    from sqlalchemy import inspect, text
    insp = inspect(eng)
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in have:
                continue
            try:
                with eng.begin() as con:
                    typ = col.type.compile(eng.dialect)
                    default = ""
                    if col.default is not None and getattr(col.default, "is_scalar", False):
                        v = col.default.arg
                        default = f" DEFAULT {int(v)}" if isinstance(v, bool) else (
                            f" DEFAULT {v}" if isinstance(v, (int, float)) else f" DEFAULT '{v}'")
                    con.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {typ}{default}'))
            except Exception:  # another process (bot/web start together) added it first
                pass


def init_db(eng=None):
    from . import models  # noqa: F401  (register tables)
    eng = eng or engine
    Base.metadata.create_all(eng)
    ensure_columns(eng)
