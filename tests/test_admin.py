"""Admin-jogosultság: végleges törlés, visszajelzések, statisztika, diagnosztika csak adminnak."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.auth import create_user
from app.cli import main as cli_main
from app.db import session_factory
from app.main import create_app
from app.models import AppUser
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}
ADMIN_ONLY = [("get", "/api/feedback"), ("get", "/api/feedback.csv"), ("get", "/api/usage"),
              ("get", "/api/admin/report"), ("delete", "/api/feedback/999")]


def _client() -> TestClient:
    return TestClient(create_app(make_settings(), MockZelloClient(n_searchers=2), start_background=False))


def test_non_admin_is_forbidden_admin_allowed() -> None:
    with _client() as c:
        with session_factory()() as db:
            create_user(db, "iranyito", "Hosszu-Ut-Irany-7")
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        mid = c.post("/api/missions", headers=H, json={"name": "Gyakorlat"}).json()["id"]
        assert c.get("/api/auth/me").json()["is_admin"] is True
        c.post("/api/auth/logout", headers=H)

        c.post("/api/auth/login", json={"username": "iranyito", "password": "Hosszu-Ut-Irany-7"})
        assert c.get("/api/auth/me").json()["is_admin"] is False
        for method, path in ADMIN_ONLY:
            assert getattr(c, method)(path, headers=H).status_code == 403, path
        assert c.delete(f"/api/missions/{mid}", headers=H).status_code == 403
        # a normál irányítói munka megy
        assert c.post("/api/feedback", headers=H, json={"text": "jó lett"}).status_code == 201
        assert c.post(f"/api/missions/{mid}/close", headers=H).status_code == 200
        c.post("/api/auth/logout", headers=H)

        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        for path in ("/api/feedback", "/api/feedback.csv", "/api/usage", "/api/admin/report"):
            assert c.get(path).status_code == 200, path
        assert c.delete(f"/api/missions/{mid}", headers=H).status_code == 200


def test_cli_set_admin_keeps_last_admin(tmp_path, monkeypatch, capsys) -> None:
    import pytest

    from app.config import get_settings

    monkeypatch.setenv("MOCK_MODE", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'x.db'}")
    get_settings.cache_clear()
    try:
        cli_main(["list-users"])
        with session_factory()() as db:
            create_user(db, "fonok", "Zold-Fenyo-Hegy-9", is_admin=True)
            create_user(db, "anna", "Piros-Alma-Kert-3")
        with pytest.raises(SystemExit):
            cli_main(["set-admin", "fonok", "--off"])  # utolsó admin
        cli_main(["set-admin", "anna", "--on"])
        cli_main(["set-admin", "fonok", "--off"])
        with session_factory()() as db:
            admins = {u.username for u in db.query(AppUser).filter(AppUser.is_admin.is_(True))}
        assert admins == {"anna"}
        with pytest.raises(SystemExit):
            cli_main(["delete-user", "anna"])
    finally:
        get_settings.cache_clear()


def test_cli_backup_is_consistent_private_and_rotated(tmp_path) -> None:
    import sqlite3

    from app.cli import backup_sqlite

    src = tmp_path / "zello_sar.db"
    con = sqlite3.connect(src)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (42)")
    con.commit()
    dest = tmp_path / "backups"
    for i in range(4):
        (dest / f"zello_sar-2000010{i}-000000.db").parent.mkdir(exist_ok=True)
        (dest / f"zello_sar-2000010{i}-000000.db").write_bytes(b"")
    out = backup_sqlite(f"sqlite:///{src}", str(dest), keep=2)
    con.close()
    assert sqlite3.connect(out).execute("SELECT x FROM t").fetchone() == (42,)
    left = sorted(p.name for p in dest.glob("zello_sar-*.db"))
    assert len(left) == 2 and left[-1] == out.replace("\\", "/").rsplit("/", 1)[-1]


def test_admin_creates_zello_user_via_api() -> None:
    """#6: Zello-fiók létrehozása az appból – csak admin; ideiglenes jelszó egyszer; ütközés 409."""
    from app.auth import create_user as create_app_user

    with _client() as c:
        with session_factory()() as db:
            create_app_user(db, "iranyito", "Titkos-jelszo-42")
        c.post("/api/auth/login", json={"username": "iranyito", "password": "Titkos-jelszo-42"})
        assert c.post("/api/zello/users", headers=H, json={"username": "uj.kereso"}).status_code == 403
        c.post("/api/auth/logout", headers=H)
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        r = c.post("/api/zello/users", headers=H, json={"username": "Uj.Kereso", "full_name": "Új Kereső",
                                                          "channels": ["Keresés"]})
        assert r.status_code == 201, r.text
        d = r.json()
        assert d["username"] == "uj.kereso" and len(d["password"]) >= 12
        assert "uj.kereso" in [u["username"] for u in c.get("/api/zello/users").json()]
        assert c.post("/api/zello/users", headers=H, json={"username": "uj.kereso"}).status_code == 409
        for bad in ("a@b.hu", "szóköz van", "admin", "x"):
            assert c.post("/api/zello/users", headers=H, json={"username": bad}).status_code in (400, 422), bad
