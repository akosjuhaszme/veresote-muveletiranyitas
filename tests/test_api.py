"""Végponttól végpontig: bejelentkezés, bevetés, pollozás (mock), lefedettség, export, törlés."""

from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def env():
    import time

    clk = Clock(time.time() - 1800)
    mock = MockZelloClient(n_searchers=4, clock=clk)
    app = create_app(make_settings(), mock, start_background=False)
    with TestClient(app) as c:
        yield c, mock, clk


def login(c: TestClient) -> None:
    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
    assert r.status_code == 200


def test_requires_login(env) -> None:
    c, *_ = env
    assert c.get("/api/missions").status_code == 401
    assert c.get("/", follow_redirects=False).status_code in (302, 307)
    assert c.post("/api/auth/login", json={"username": "admin", "password": "rossz"}).status_code == 401


def test_csrf_header_required(env) -> None:
    c, *_ = env
    login(c)
    assert c.post("/api/missions", json={"name": "x"}).status_code == 403


def test_zello_users_hides_technical_accounts() -> None:
    mock = MockZelloClient(n_searchers=4)
    app = create_app(make_settings(ZELLO_HIDDEN_USERS="Kovacs.Peter, echo"), mock, start_background=False)
    with TestClient(app) as c:
        login(c)
        names = [u["username"] for u in c.get("/api/zello/users").json()]
    assert names and "kovacs.peter" not in names


def test_full_mission_flow(env) -> None:
    import time

    c, mock, clk = env
    login(c)
    users = c.get("/api/zello/users").json()
    names = [u["username"] for u in users]
    assert "kovacs.peter" in names
    r = c.post("/api/missions", headers=H, json={
        "name": "Gyakorlat",
        "teams": [{"name": "Alfa"}],
        "participants": [{"zello_username": u, "display_name": u} for u in names[:3]],
    })
    assert r.status_code == 201, r.text
    m = r.json()
    mid = m["id"]
    # párhuzamos bevetés megengedett (több helyszín); itt azonnal lezárjuk, hogy ne zavarjon
    other = c.post("/api/missions", headers=H, json={"name": "Másik"})
    assert other.status_code == 201
    assert c.post(f"/api/missions/{other.json()['id']}/close", headers=H).status_code == 200

    # pollozás: a szimulátor órája a bevetés indítása után jár
    poller = c.app.state.poller
    import asyncio

    for step in range(10):
        clk.t = time.time() + step * 30
        mock._t0 = mock._t0  # noqa
        asyncio.run(poller.poll_once())

    # demó szektor + csapat hozzárendelés
    demo = c.get("/api/mock/sectors").json()
    r = c.post(f"/api/missions/{mid}/sectors", headers=H, json={
        "name": "S1", "geometry": demo["features"][0]["geometry"], "team_id": m["teams"][0]["id"]})
    assert r.status_code == 201
    files = {"file": ("szektorok.geojson", io.BytesIO(json.dumps(demo).encode()), "application/geo+json")}
    r = c.post(f"/api/missions/{mid}/sectors/import", headers=H, files=files)
    assert r.status_code == 201 and len(r.json()) == 4

    live = c.get(f"/api/missions/{mid}/live").json()
    assert len(live["searchers"]) == 3
    tracks = c.get(f"/api/missions/{mid}/tracks").json()
    assert sum(len(v) for v in tracks["users"].values()) > 0
    cov = c.get(f"/api/missions/{mid}/coverage").json()
    assert cov["area_m2"] > 0 and len(cov["sectors"]) == 5

    r = c.post(f"/api/missions/{mid}/close", headers=H)
    assert r.status_code == 200 and r.json()["mission"]["status"] == "closed"
    assert r.json()["backfill"]["history_available"] is True

    for fmt in ("gpx", "kml", "geojson"):
        r = c.get(f"/api/missions/{mid}/export.{fmt}")
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    fc = json.loads(c.get(f"/api/missions/{mid}/export.geojson").content)
    assert {f["properties"]["kind"] for f in fc["features"]} == {"track", "sector", "coverage"}

    r = c.delete(f"/api/missions/{mid}", headers=H)
    assert r.status_code == 200 and r.json()["points_deleted"] > 0
    assert c.get(f"/api/missions/{mid}").status_code == 404


def test_no_collection_without_active_mission(env) -> None:
    import asyncio

    c, *_ = env
    assert asyncio.run(c.app.state.poller.poll_once()) == 0


def test_retention_purge(db, mission) -> None:
    from sqlalchemy import select

    from app.models import LocationPoint, Mission
    from app.services.retention import purge_expired

    db.add(LocationPoint(mission_id=mission.id, username="anna", ts=mission.started_at + 5, lat=47.6, lon=19.2))
    mission.status, mission.ended_at = "closed", mission.started_at + 3600
    db.commit()
    assert purge_expired(db, 90, now=mission.ended_at + 89 * 86400) == 0
    assert purge_expired(db, 90, now=mission.ended_at + 91 * 86400) == 1
    assert db.scalars(select(Mission)).first() is None
    assert db.scalars(select(LocationPoint)).first() is None
