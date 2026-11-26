"""Felhasználókezelés, ideiglenes jelszó, kötelező jelszócsere, letiltás."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


def _login(c: TestClient, u: str, p: str) -> int:
    return c.post("/api/auth/login", json={"username": u, "password": p}).status_code


def test_user_lifecycle_temp_password_and_forced_change() -> None:
    app = create_app(make_settings(), MockZelloClient(), start_background=False)
    with TestClient(app) as admin, TestClient(app) as anna:
        assert _login(admin, "admin", "admin-jelszo") == 200
        r = admin.post("/api/users", headers=H, json={"username": "anna.kiss"})
        assert r.status_code == 201
        uid, temp = r.json()["user"]["id"], r.json()["temp_password"]
        assert admin.post("/api/users", headers=H, json={"username": "Anna.Kiss"}).status_code == 409
        assert admin.post("/api/users", headers=H, json={"username": "rossz név"}).status_code == 400

        # ideiglenes jelszóval csak a jelszócsere megy
        assert _login(anna, "anna.kiss", temp) == 200
        assert anna.get("/api/auth/me").json()["must_change_password"] is True
        assert anna.get("/api/missions").status_code == 403
        assert anna.get("/api/users").status_code == 403
        bad = anna.post("/api/auth/password", headers=H, json={"current_password": temp, "new_password": "rovid"})
        assert bad.status_code == 400
        ok = anna.post("/api/auth/password", headers=H,
                       json={"current_password": temp, "new_password": "Erős-jelszó-2026"})
        assert ok.status_code == 200 and ok.json()["must_change_password"] is False
        assert anna.get("/api/missions").status_code == 200  # ez a munkamenet megmaradt
        assert anna.get("/api/users").status_code == 403  # nem admin

        # elfelejtett jelszó: admin új ideiglenes jelszót ad → a régi munkamenet megszűnik
        r2 = admin.post(f"/api/users/{uid}/reset-password", headers=H)
        assert r2.status_code == 200
        assert anna.get("/api/missions").status_code == 401
        assert _login(anna, "anna.kiss", "Erős-jelszó-2026") == 401
        assert _login(anna, "anna.kiss", r2.json()["temp_password"]) == 200

        # letiltás: azonnal kijelentkezik, nem tud belépni
        assert admin.patch(f"/api/users/{uid}", headers=H, json={"disabled": True}).status_code == 200
        assert anna.get("/api/auth/me").status_code == 401
        assert _login(anna, "anna.kiss", r2.json()["temp_password"]) == 401

        # admin önmagát / az utolsó admint nem zárhatja ki
        me_id = next(u["id"] for u in admin.get("/api/users").json() if u["username"] == "admin")
        assert admin.patch(f"/api/users/{me_id}", headers=H, json={"is_admin": False}).status_code == 400
        assert admin.delete(f"/api/users/{me_id}", headers=H).status_code == 400
        assert admin.delete(f"/api/users/{uid}", headers=H).status_code == 200
        assert [u["username"] for u in admin.get("/api/users").json()] == ["admin"]


def test_password_change_requires_current_password() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        _login(c, "admin", "admin-jelszo")
        r = c.post("/api/auth/password", headers=H, json={"current_password": "rossz", "new_password": "Uj-jelszo-12345"})
        assert r.status_code == 400
        r = c.post("/api/auth/password", headers={}, json={"current_password": "admin-jelszo",
                                                           "new_password": "Uj-jelszo-12345"})
        assert r.status_code == 403  # CSRF fejléc nélkül nem
