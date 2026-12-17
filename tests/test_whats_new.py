from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app.db import init_engine, session_factory
from app.main import create_app
from app.models import AppUser
from app.services.changelog import changelog_sections, parse_version, whats_new
from app.version import APP_VERSION
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


def test_parse_version() -> None:
    assert parse_version("2026.12.01") == (2026, 12, 1)
    assert parse_version("2026.12.01.2") == (2026, 12, 1, 2)
    assert parse_version("Következő kiadás") is None
    assert parse_version("2026.12.1") is None


def test_changelog_sections_parses_groups_and_continuations(tmp_path) -> None:
    path = tmp_path / "CHANGELOG.md"
    path.write_text(
        "## Következő kiadás\n\n**Új**\n- későbbi\n\n"
        "## 2026.12.01\n\n**Új**\n- első sor\n  folytatás\n"
        "**Javítás**\n- rendben\n\n## Megjegyzések\n- kihagyandó\n",
        encoding="utf-8",
    )

    assert changelog_sections(path) == [
        {"version": "2026.12.01", "groups": [
            {"title": "Új", "items": ["első sor folytatás"]},
            {"title": "Javítás", "items": ["rendben"]},
        ]}
    ]


def test_whats_new_selects_current_or_intervening_versions() -> None:
    sections = [{"version": f"2026.12.{day:02d}", "groups": []} for day in range(1, 9)]
    assert [s["version"] for s in whats_new(None, "2026.12.08", sections)] == ["2026.12.08"]
    assert [s["version"] for s in whats_new("2026.12.03", "2026.12.08", sections)] == [
        "2026.12.08", "2026.12.07", "2026.12.06", "2026.12.05", "2026.12.04",
    ]
    assert whats_new("2026.12.08", "2026.12.08", sections) == []


def test_whats_new_api_and_password_change_gate(tmp_path) -> None:
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        f"## {APP_VERSION}\n\n**Új**\n- Aktuális kiadás\n\n"
        "## 2026.11.26\n\n**Javítás**\n- Korábbi kiadás\n",
        encoding="utf-8",
    )
    settings = make_settings(CHANGELOG_PATH=str(changelog))
    with TestClient(create_app(settings, MockZelloClient(), start_background=False)) as client:
        assert client.get("/api/auth/whats-new").status_code == 401
        client.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})

        response = client.get("/api/auth/whats-new")
        assert response.status_code == 200
        assert response.json() == {
            "version": APP_VERSION,
            "show": True,
            "sections": [{"version": APP_VERSION, "groups": [{"title": "Új", "items": ["Aktuális kiadás"]}]}],
        }
        assert client.post("/api/auth/whats-new/seen").status_code == 403
        assert client.post("/api/auth/whats-new/seen", headers=H).json() == {"ok": True}
        assert client.get("/api/auth/whats-new").json()["show"] is False
        all_sections = client.get("/api/auth/whats-new?all=1").json()["sections"]
        assert [x["version"] for x in all_sections] == [APP_VERSION, "2026.11.26"]

        with session_factory()() as db:
            user = db.scalar(select(AppUser).where(AppUser.username == "admin"))
            assert user is not None
            user.last_seen_version = None
            user.must_change_password = True
            db.commit()
        assert client.get("/api/auth/whats-new").json()["show"] is False


def test_migration_adds_last_seen_version_to_old_app_user(tmp_path) -> None:
    database = tmp_path / "old.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE app_user (id INTEGER PRIMARY KEY, username VARCHAR(64), "
            "password_hash VARCHAR(128), is_admin BOOLEAN, created_at INTEGER, "
            "must_change_password BOOLEAN NOT NULL DEFAULT 0, disabled BOOLEAN NOT NULL DEFAULT 0, "
            "last_login_at INTEGER)"
        )

    engine = init_engine(f"sqlite:///{database}")
    columns = {column["name"] for column in inspect(engine).get_columns("app_user")}
    assert "last_seen_version" in columns


def test_seen_never_downgrades_and_stores_shown_version(tmp_path) -> None:
    settings = make_settings(CHANGELOG_PATH=str(tmp_path / "nincs.md"))
    with TestClient(create_app(settings, MockZelloClient(), start_background=False)) as client:
        client.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})

        def stored() -> str | None:
            with session_factory()() as db:
                return db.scalar(select(AppUser.last_seen_version).where(AppUser.username == "admin"))

        # a megjelenített (régebbi) verzió kerül tárolásra, nem a futó
        assert client.post("/api/auth/whats-new/seen", headers=H, json={"version": "2026.11.26"}).status_code == 200
        assert stored() == "2026.11.26"
        # a futónál újabb / érvénytelen érték helyett a futó verzió
        client.post("/api/auth/whats-new/seen", headers=H, json={"version": "2099.01.01"})
        assert stored() == APP_VERSION
        # visszafelé nem léptet (pl. visszaállított kiadás után)
        with session_factory()() as db:
            db.scalar(select(AppUser).where(AppUser.username == "admin")).last_seen_version = "2099.01.01"
            db.commit()
        client.post("/api/auth/whats-new/seen", headers=H)
        assert stored() == "2099.01.01"
        assert client.get("/api/auth/whats-new").json()["show"] is False
