"""Verziószám: /healthz, /api/status, visszajelzéshez mentve, CSV-ben."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from app.main import create_app
from app.version import APP_VERSION, build_commit, version_string
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


def test_app_version_format() -> None:
    assert re.match(r"^\d{4}\.\d{2}\.\d{2}(\.\d+)?$", APP_VERSION), (
        f"APP_VERSION '{APP_VERSION}' formátuma érvénytelen. Elvárt: ÉÉÉÉ.HH.NN(.szám)?"
    )


def test_commit_from_env(monkeypatch) -> None:
    build_commit.cache_clear()
    monkeypatch.setenv("APP_COMMIT", "ABCDEF1234567")
    try:
        assert build_commit() == "abcdef1" and version_string() == f"{APP_VERSION} (abcdef1)"
        monkeypatch.setenv("APP_COMMIT", "nem-sha; rm -rf")
        build_commit.cache_clear()
        assert "rm" not in version_string()  # csak érvényes hash kerülhet ki
    finally:
        build_commit.cache_clear()


def test_version_in_health_status_and_feedback() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        h = c.get("/healthz").json()  # belépés nélkül is (telepítés-ellenőrzéshez)
        assert h["ok"] and h["version"] == APP_VERSION and h["label"].startswith(APP_VERSION)
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        assert c.get("/api/status").json()["version"]["version"] == APP_VERSION
        c.post("/api/feedback", headers=H, json={"category": "hiba", "text": "valami nem jó"})
        fb = c.get("/api/feedback").json()[0]
        assert fb["app_version"] == version_string()
        csv = c.get("/api/feedback.csv").text
        assert "Verzió" in csv.splitlines()[0] and version_string() in csv
