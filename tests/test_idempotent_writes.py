"""Idempotens rögzítés (írási sor 1. rész): client_op_id és client_ts a naplóbejegyzésen és a fix ponton."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app.db import init_engine, session_factory
from app.main import create_app
from app.models import MissionEvent, Poi
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        yield c


def _mission(c: TestClient, name: str = "Írási sor") -> int:
    return c.post("/api/missions", headers=H, json={"name": name}).json()["id"]


def _count(model: type, mid: int, **where: str) -> int:
    with session_factory()() as db:
        q = select(model).where(model.mission_id == mid)
        for k, v in where.items():
            q = q.where(getattr(model, k) == v)
        return len(db.scalars(q).all())


def test_note_with_same_op_id_is_recorded_once(client: TestClient) -> None:
    mid = _mission(client)
    body = {"text": "Első üzenet", "client_op_id": "op-note-12345678"}
    r1 = client.post(f"/api/missions/{mid}/log/note", headers=H, json=body)
    assert r1.status_code == 201 and r1.json()["duplicate"] is False
    r2 = client.post(f"/api/missions/{mid}/log/note", headers=H, json=body)
    assert r2.status_code == 200 and r2.json()["duplicate"] is True
    assert r2.json()["id"] == r1.json()["id"] and r2.json()["ts"] == r1.json()["ts"]
    assert _count(MissionEvent, mid, kind="note") == 1


def test_note_without_op_id_keeps_old_behaviour(client: TestClient) -> None:
    mid = _mission(client)
    for _ in range(2):
        assert client.post(f"/api/missions/{mid}/log/note", headers=H, json={"text": "Nincs op"}).status_code == 201
    assert _count(MissionEvent, mid, kind="note") == 2


def test_op_id_is_unique_per_mission_only(client: TestClient) -> None:
    m1, m2 = _mission(client, "A"), _mission(client, "B")
    body = {"text": "x", "client_op_id": "op-shared-1234"}
    assert client.post(f"/api/missions/{m1}/log/note", headers=H, json=body).status_code == 201
    assert client.post(f"/api/missions/{m2}/log/note", headers=H, json=body).status_code == 201


def test_client_ts_used_only_within_window(client: TestClient) -> None:
    mid = _mission(client)
    now = int(time.time())

    def post(ts: int, op: str) -> int:
        return client.post(f"/api/missions/{mid}/log/note", headers=H,
                           json={"text": "t", "client_ts": ts, "client_op_id": op}).json()["ts"]

    assert post(now - 3600, "op-ts-0001") == now - 3600
    assert abs(post(now - 13 * 3600, "op-ts-0002") - now) < 5  # túl régi → szerveridő
    assert abs(post(now + 300, "op-ts-0003") - now) < 5  # jövőbeli → szerveridő


@pytest.mark.parametrize("op", ["rövid", "a;b-cdefgh", "a" * 65, "ékezetes-azonosító"])
def test_invalid_op_id_rejected(client: TestClient, op: str) -> None:
    mid = _mission(client)
    assert client.post(f"/api/missions/{mid}/log/note", headers=H,
                       json={"text": "x", "client_op_id": op}).status_code == 422
    assert client.post(f"/api/missions/{mid}/pois", headers=H,
                       json={"kind": "wc", "lat": 47.6, "lon": 19.2, "client_op_id": op}).status_code == 422


def test_poi_with_same_op_id_is_recorded_once(client: TestClient) -> None:
    mid = _mission(client)
    body = {"kind": "wc", "lat": 47.61, "lon": 19.21, "client_op_id": "op-poi-12345678"}
    r1 = client.post(f"/api/missions/{mid}/pois", headers=H, json=body)
    assert r1.status_code == 201
    r2 = client.post(f"/api/missions/{mid}/pois", headers=H, json=body)
    assert r2.status_code == 200 and r2.json()["id"] == r1.json()["id"]
    assert _count(Poi, mid) == 1
    assert _count(MissionEvent, mid, kind="poi_add") == 1


def test_unique_kind_retry_is_not_conflict(client: TestClient) -> None:
    mid = _mission(client)
    body = {"kind": "command", "lat": 47.65, "lon": 19.28, "client_op_id": "op-cmd-12345678"}
    assert client.post(f"/api/missions/{mid}/pois", headers=H, json=body).status_code == 201
    assert client.post(f"/api/missions/{mid}/pois", headers=H, json=body).status_code == 200
    # másik op-azonosítóval továbbra is 409 (egyedi fajta)
    other = dict(body, client_op_id="op-cmd-87654321")
    assert client.post(f"/api/missions/{mid}/pois", headers=H, json=other).status_code == 409


def test_migration_adds_columns_and_unique_indexes(tmp_path) -> None:
    database = tmp_path / "old.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE mission (id INTEGER PRIMARY KEY, name VARCHAR(200), started_at INTEGER)")
        conn.execute("CREATE TABLE mission_event (id INTEGER PRIMARY KEY, mission_id INTEGER, ts INTEGER, "
                     "kind VARCHAR(32), actor VARCHAR(64), participant_id INTEGER, text TEXT, lat FLOAT, lon FLOAT)")
        conn.execute("CREATE TABLE poi (id INTEGER PRIMARY KEY, mission_id INTEGER, kind VARCHAR(32), "
                     "name VARCHAR(100), lat FLOAT, lon FLOAT, note TEXT, created_at INTEGER, created_by VARCHAR(64))")
    engine = init_engine(f"sqlite:///{database}")
    insp = inspect(engine)
    for table, index in (("mission_event", "ux_event_client_op"), ("poi", "ux_poi_client_op")):
        assert "client_op_id" in {c["name"] for c in insp.get_columns(table)}
        idx = {i["name"]: i for i in insp.get_indexes(table)}
        assert idx[index]["unique"]
