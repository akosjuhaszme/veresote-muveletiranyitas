"""Kijelölt offline-irányítógépek és a személyes API-másolat engedélyezése."""

from __future__ import annotations

import hashlib
import time

from fastapi.testclient import TestClient

from app.db import session_factory
from app.main import create_app
from app.models import TrustedDevice
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


def _login(c: TestClient, u: str = "admin", p: str = "admin-jelszo") -> int:
    return c.post("/api/auth/login", json={"username": u, "password": p}).status_code


def test_devices_require_admin() -> None:
    app = create_app(make_settings(), MockZelloClient(), start_background=False)
    with TestClient(app) as admin, TestClient(app) as anna:
        assert admin.post("/api/devices", headers=H, json={"name": "Központ"}).status_code == 401
        assert _login(admin) == 200
        created = admin.post("/api/users", headers=H, json={"username": "anna.kiss"})
        assert created.status_code == 201
        assert _login(anna, "anna.kiss", created.json()["temp_password"]) == 200
        changed = anna.post("/api/auth/password", headers=H, json={
            "current_password": created.json()["temp_password"], "new_password": "Erős-jelszó-2026",
        })
        assert changed.status_code == 200
        assert anna.post("/api/devices", headers=H, json={"name": "Saját gép"}).status_code == 403


def test_designated_device_cookie_and_hash_are_stored() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        assert _login(c) == 200
        response = c.post("/api/devices", headers=H, json={"name": "Irányító laptop"})
        assert response.status_code == 201
        token = c.cookies.get("zsar_device")
        assert token and "HttpOnly" in response.headers["set-cookie"]
        assert response.json()["this_device"] is True
        with session_factory()() as db:
            device = db.get(TrustedDevice, response.json()["id"])
            assert device is not None
            assert device.token_hash == hashlib.sha256(token.encode()).hexdigest()
            assert token != device.token_hash


def test_offline_allow_requires_trusted_device_and_revocation_removes_it() -> None:
    app = create_app(make_settings(), MockZelloClient(), start_background=False)
    with TestClient(app) as designated, TestClient(app) as ordinary:
        assert _login(designated) == 200
        created = designated.post("/api/devices", headers=H, json={"name": "Központ"})
        assert created.status_code == 201
        allow = designated.get("/api/missions").headers.get("X-Offline-Allow")
        assert allow is not None and int(allow) > int(time.time())
        assert _login(ordinary) == 200
        assert "X-Offline-Allow" not in ordinary.get("/api/missions").headers

        assert designated.delete(f"/api/devices/{created.json()['id']}", headers=H).status_code == 200
        assert "X-Offline-Allow" not in designated.get("/api/missions").headers
        assert designated.get("/api/auth/me").json()["offline_device"] is None


def test_device_list_never_returns_token() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        assert _login(c) == 200
        assert c.post("/api/devices", headers=H, json={"name": "Központ"}).status_code == 201
        response = c.get("/api/devices")
        assert response.status_code == 200
        assert "token" not in response.text


def test_logged_out_device_does_not_get_offline_allow() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        assert _login(c) == 200
        assert c.post("/api/devices", headers=H, json={"name": "Központ"}).status_code == 201
        assert c.post("/api/auth/logout", headers=H).status_code == 200
        response = c.get("/api/missions")
        assert response.status_code == 401
        assert "X-Offline-Allow" not in response.headers
