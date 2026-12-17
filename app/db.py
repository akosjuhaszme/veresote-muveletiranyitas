"""Adatbázis-kapcsolat (SQLite + SQLAlchemy 2.x)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def init_engine(url: str) -> Engine:
    """Létrehozza (vagy lecseréli) a globális engine-t és a táblákat."""
    global _engine, _SessionLocal
    if url.startswith("sqlite:///") and not url.startswith("sqlite:///:memory:"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)

    kwargs: dict = {"connect_args": {"check_same_thread": False}} if url.startswith("sqlite") else {}
    if url in ("sqlite://", "sqlite:///:memory:"):
        from sqlalchemy.pool import StaticPool

        kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record) -> None:  # type: ignore[no-untyped-def]
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    from app import models  # noqa: F401  (táblák regisztrálása)

    Base.metadata.create_all(engine)
    _migrate(engine)
    _engine = engine
    _SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    return engine


# Egyszerű, előre-kompatibilis migrációk: hiányzó oszlopok hozzáadása a meglévő adatbázisokhoz.
_ADDED_COLUMNS: dict[str, dict[str, str]] = {
    "participant": {"roles": "VARCHAR(200) NOT NULL DEFAULT ''", "callsign": "VARCHAR(60)"},
    "mission": {"dispatch_channel": "VARCHAR(200)"},
    "radio_message": {"audio_attempts": "INTEGER NOT NULL DEFAULT 0", "audio_error": "VARCHAR(300)"},
    "app_user": {"must_change_password": "BOOLEAN NOT NULL DEFAULT 0", "disabled": "BOOLEAN NOT NULL DEFAULT 0",
                 "last_login_at": "INTEGER", "last_seen_version": "VARCHAR(40)"},
    "poi": {"found_by": "VARCHAR(200)", "found_at": "INTEGER", "client_op_id": "VARCHAR(64)"},
    "mission_event": {"client_op_id": "VARCHAR(64)"},
    "feedback": {"app_version": "VARCHAR(40)", "issue_number": "INTEGER", "status": "VARCHAR(16)",
                 "fixed_version": "VARCHAR(40)"},
}


def _migrate(engine: Engine) -> None:
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in _ADDED_COLUMNS.items():
            existing = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))

        # Idempotens rögzítést segítő részleges egyedi indexek
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_event_client_op ON mission_event(mission_id, client_op_id) WHERE client_op_id IS NOT NULL"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_poi_client_op ON poi(mission_id, client_op_id) WHERE client_op_id IS NOT NULL"))


def session_factory() -> sessionmaker[Session]:
    if _SessionLocal is None:
        raise RuntimeError("Az adatbázis nincs inicializálva")
    return _SessionLocal


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    db = session_factory()()
    try:
        yield db
    finally:
        db.close()
