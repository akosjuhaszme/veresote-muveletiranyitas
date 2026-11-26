"""Frissítés után a böngésző ne a régi, gyorsítótárazott JS/CSS-t futtassa (#25, #27)."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from app.main import create_app
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings


def test_pages_reference_hashed_assets_and_revalidate() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        login = c.get("/login")
        assert login.headers["cache-control"] == "no-cache"
        assert re.search(r'src="/static/login\.js\?v=[0-9a-f]{10}"', login.text)
        assert re.search(r'href="/static/style\.css\?v=[0-9a-f]{10}"', login.text)
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        idx = c.get("/")
        assert idx.headers["cache-control"] == "no-cache"
        m = re.search(r'src="/static/app\.js\?v=([0-9a-f]{10})"', idx.text)
        assert m
        js = c.get(f"/static/app.js?v={m.group(1)}")
        assert js.status_code == 200 and js.headers["cache-control"] == "no-cache" and js.headers.get("etag")
        # változatlan fájl: ETag-gel 304 (olcsó újraellenőrzés)
        assert c.get("/static/app.js", headers={"If-None-Match": js.headers["etag"]}).status_code == 304
        assert c.get("/static/style.css").headers["cache-control"] == "no-cache"


def test_service_worker_served_from_root_with_own_csp() -> None:
    """Offline-képes kliens (HA 1. lépés): a service worker a gyökérről, gyorsítótár nélkül, saját CSP-vel."""
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        r = c.get("/sw.js")  # belépés nélkül is (a böngésző a regisztrációkor kéri)
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/javascript")
        assert r.headers["cache-control"] == "no-cache"
        assert r.headers["content-security-policy"] == "default-src 'none'; connect-src 'self' https:"
        assert "clear-data" in r.text and 'req.method !== "GET"' in r.text  # módosító kérést nem tárol
        assert "X-Offline-Allow" in r.text
