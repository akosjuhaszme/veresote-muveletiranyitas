"""Naplófájl, böngészőhibák rögzítése, diagnosztikai jelentés."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.report import build_report, read_log_lines
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


def test_logfile_client_errors_and_report(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    app = create_app(make_settings(LOG_DIR=str(log_dir), AUDIO_DIR=str(tmp_path / "a")),
                     MockZelloClient(n_searchers=1), start_background=False)
    try:
        with TestClient(app) as c:
            assert c.post("/api/client-error", headers=H, json={"message": "x"}).status_code == 401
            c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
            m = c.post("/api/missions", headers=H, json={"name": "Jelentés teszt"}).json()
            r = c.post("/api/client-error", headers=H, json={
                "message": "TypeError: x is undefined\nhamis sor ERROR app.hack: injektált", "source": "app.js",
                "line": 42, "stack": "at f (app.js:42)\nat g (app.js:50)", "context": "mobil · Keresők"})
            assert r.status_code == 204
            logging.getLogger("app.test").error("Zello hiba sid=TITKOSSID password=TITOK code 301")
            c.post("/api/feedback", headers=H, json={"category": "hiba", "text": "A térkép\nlassú volt",
                                                      "mission_id": m["id"]})
            c.get(f"/api/missions/{m['id']}/export.gpx")
            for h in logging.getLogger().handlers:
                h.flush()
            text = (log_dir / "app.log").read_text(encoding="utf-8")
            assert "KLIENS-HIBA [admin]" in text and "TITKOSSID" not in text and "password=***" in text
            # a kliens által küldött sortörés nem tud hamis naplósort létrehozni
            assert not any(line.startswith("hamis sor") for line in text.splitlines())

            import time

            lines = read_log_lines(str(log_dir), time.time() - 3600)
            assert any(lvl == "ERROR" and name == "app.test" for _, lvl, name, _ in lines)

            from app.db import session_factory

            with session_factory()() as db:
                rep = build_report(db, str(log_dir), days=7)
            assert "Jelentés teszt" not in rep  # a bevetés neve nem kerül a jelentésbe
            assert "## Bevetések (1)" in rep and "1 böngészőhiba" in rep and "TypeError" in rep
            assert "A térkép lassú volt" in rep and "Export GPX" in rep and "Nem használt:" in rep
            assert "TITKOSSID" not in rep and "TITOK" not in rep
    finally:
        from app.logging_setup import setup_logging

        setup_logging("INFO")  # a fájlkezelő lezárása a többi teszt előtt


def test_report_without_logdir(db) -> None:
    rep = build_report(db, "", days=3)
    assert "LOG_DIR nincs beállítva" in rep and "## Visszajelzések (0)" in rep
