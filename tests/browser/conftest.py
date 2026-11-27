"""Böngészőtesztek (Playwright + Chromium): valódi uvicorn-szerver mock módban, saját ideiglenes adatbázissal.

Futtatás: `pytest -m browser` (előtte egyszer: `python -m playwright install chromium`).
A localhost biztonságos környezet, így a service worker is regisztrál.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ADMIN = ("admin", "admin-jelszo")
H = {"Content-Type": "application/json", "X-Requested-With": "zello-sar"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    port = _free_port()
    db = tmp_path_factory.mktemp("bongeszo") / "teszt.db"
    env = {**os.environ, "MOCK_MODE": "true", "DATABASE_URL": f"sqlite:///{db.as_posix()}",
           "SECRET_KEY": "csak-bongeszoteszthez", "COOKIE_SECURE": "false",
           "ADMIN_USERNAME": ADMIN[0], "ADMIN_PASSWORD": ADMIN[1], "LOG_LEVEL": "WARNING",
           "GITHUB_FEEDBACK_TOKEN": "", "W3W_API_KEY": "", "PYTHONPATH": str(ROOT)}
    workdir = db.parent  # üres mappa: a repó (fejlesztői) .env fájlját a tesztszerver ne olvassa be
    log_path = db.with_suffix(".log")
    # a napló fájlba megy: egy ki nem olvasott pipe megtelne, és megakasztaná a szervert
    with open(log_path, "wb") as log:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
                                 "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
                                cwd=workdir, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://localhost:{port}"
    try:
        for _ in range(100):
            if proc.poll() is not None:
                break
            try:
                if urllib.request.urlopen(f"{base}/healthz", timeout=1).status == 200:
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("A tesztszerver nem indult el időben")
        if proc.poll() is not None:
            raise RuntimeError("A tesztszerver leállt: " + log_path.read_text(errors="replace")[-2000:])
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


@pytest.fixture
def browser_context_args(browser_context_args, server):  # type: ignore[no-untyped-def]
    """A pytest-playwright saját `context`-je (friss profil tesztenként; --tracing/--screenshot működik)."""
    return {**browser_context_args, "base_url": server, "service_workers": "allow"}


def login(page, base: str) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{base}/login")
    page.fill("input[name=username]", ADMIN[0])
    page.fill("input[name=password]", ADMIN[1])
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/")
    # a service worker az első betöltéskor települ; utána újratöltve már ő kezeli a kéréseket
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()
    page.wait_for_function("navigator.serviceWorker.controller !== null", timeout=15000)


def api_cache_paths(page) -> list[str]:  # type: ignore[no-untyped-def]
    return page.evaluate("""async () => {
        if (!(await caches.has('zsar-api-v2'))) return [];
        const c = await caches.open('zsar-api-v2');
        return (await c.keys()).map((r) => new URL(r.url).pathname);
    }""")


def designate_this_device(page, name: str = "Teszt irányítógép") -> None:  # type: ignore[no-untyped-def]
    status = page.evaluate("""async ([name, headers]) => (await fetch('/api/devices', {
        method: 'POST', headers, body: JSON.stringify({name}), credentials: 'same-origin'})).status""", [name, H])
    assert status == 201
