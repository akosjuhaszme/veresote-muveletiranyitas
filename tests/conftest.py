from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import init_engine, session_factory
from app.models import Mission, Participant


# Éles / nyilvános (COOKIE_SECURE=true) módban a gyenge példaértékekkel az app nem indul – ott ezeket használjuk.
STRONG_SECRET_KEY = "teszt-Q8v3Lr2Zk9Xw4Pq7Ns1Jd6Hf0Tb5Ym"
STRONG_ADMIN_PASSWORD = "Kek-Lepke-Erdo-42"


def make_settings(**kw) -> Settings:
    base = dict(MOCK_MODE=True, DATABASE_URL="sqlite://", SECRET_KEY="test-secret", COOKIE_SECURE=False,
                ADMIN_USERNAME="admin", ADMIN_PASSWORD="admin-jelszo")
    if kw.get("MOCK_MODE") is False or kw.get("COOKIE_SECURE") is True:
        base.update(SECRET_KEY=STRONG_SECRET_KEY, ADMIN_PASSWORD=STRONG_ADMIN_PASSWORD)
    base.update(kw)
    return Settings(_env_file=None, **base)  # type: ignore[call-arg]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def db() -> Iterator[Session]:
    init_engine("sqlite://")
    s = session_factory()()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def mission(db: Session) -> Mission:
    m = Mission(name="Teszt", started_at=1_700_000_000)
    db.add(m)
    db.flush()
    for u in ("anna", "bela"):
        db.add(Participant(mission_id=m.id, zello_username=u, display_name=u.title(), color="#ff0000"))
    db.commit()
    db.refresh(m)
    return m


@pytest.fixture(autouse=True)
def _reset_login_throttle():
    from app.auth import throttle, user_throttle

    throttle._fails.clear()
    user_throttle._fails.clear()
    yield
