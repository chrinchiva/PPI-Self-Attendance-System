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
