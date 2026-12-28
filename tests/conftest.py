import pytest
from sqlalchemy.orm import sessionmaker
from app.db import make_engine, Base
from app import models  # noqa


@pytest.fixture()
def db():
    eng = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, expire_on_commit=False)
    s = S()
    from app.seed import seed
    seed(s)
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _backups_to_tmp(tmp_path, monkeypatch):
    """Tests never write backup zips into the real data/backups folder."""
    from app.services import backup
    monkeypatch.setattr(backup, "BACKUP_DIR", str(tmp_path / "backups"))
