"""Szerepek és hívójelek."""

from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.roles import CallsignInput as C, clean_roles, compute_callsigns
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings


def test_basic_team_role() -> None:
    assert compute_callsigns([C(1, "Alfa", ["medic"])]) == {1: "Alfa Medic"}


def test_numbering_same_role_and_roleless() -> None:
    out = compute_callsigns([
        C(1, "Alfa", ["medic"]), C(2, "Alfa", ["medic"]), C(3, "Alfa", []), C(4, "Alfa", []), C(5, "Alfa", ["lead"]),
    ])
    assert out == {1: "Alfa Medic 1", 2: "Alfa Medic 2", 3: "Alfa 1", 4: "Alfa 2", 5: "Alfa Vezető"}


def test_single_roleless_in_team_with_others_gets_number() -> None:
    out = compute_callsigns([C(1, "Bravó", ["dog"]), C(2, "Bravó", [])])
    assert out == {1: "Bravó K9", 2: "Bravó 1"}


def test_alone_in_team() -> None:
    assert compute_callsigns([C(1, "Charlie", [])]) == {1: "Charlie"}


def test_drone_team_no_duplication() -> None:
    out = compute_callsigns([C(1, "Drón", ["drone"]), C(2, "drón", ["drone"])])
    assert out == {1: "Drón 1", 2: "drón 2"}


def test_override_and_no_team() -> None:
    out = compute_callsigns([C(1, "Alfa", ["medic"], "Mentő 7"), C(2, "Alfa", ["medic"]), C(3, None, ["doctor"]), C(4, None, [])])
    assert out == {1: "Mentő 7", 2: "Alfa Medic", 3: "Doki", 4: None}


def test_first_role_wins_and_unknown_dropped() -> None:
    assert clean_roles(["dog", "medic", "hacker", "dog"]) == ["medic", "dog"]
    assert compute_callsigns([C(1, "Alfa", clean_roles(["dog", "medic"]))]) == {1: "Alfa Medic"}


def test_api_roles_and_callsign() -> None:
    H = {"X-Requested-With": "zello-sar"}
    with TestClient(create_app(make_settings(), MockZelloClient(n_searchers=3), start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        assert {r["key"] for r in c.get("/api/status").json()["roles"]} >= {"medic", "doctor", "dog", "drone"}
        m = c.post("/api/missions", headers=H, json={
            "name": "Hívójel", "teams": [{"name": "Alfa"}, {"name": "Drón"}],
            "participants": [{"zello_username": "kovacs.peter"}, {"zello_username": "nagy.anna"}]}).json()
        alfa, dron = (t["id"] for t in m["teams"])
        p1, p2 = (p["id"] for p in m["participants"])
        c.patch(f"/api/participants/{p1}", headers=H, json={"team_id": alfa, "roles": ["medic", "xss<script>"]})
        m = c.patch(f"/api/participants/{p2}", headers=H, json={"team_id": dron, "roles": ["drone"]}).json()
        ps = {p["id"]: p for p in m["participants"]}
        assert ps[p1]["callsign"] == "Alfa Medic" and ps[p1]["roles"] == ["medic"]
        assert ps[p2]["callsign"] == "Drón"
        m = c.patch(f"/api/participants/{p1}", headers=H, json={"callsign": "Mentő 1"}).json()
        assert {p["id"]: p for p in m["participants"]}[p1]["callsign"] == "Mentő 1"
        m = c.patch(f"/api/participants/{p1}", headers=H, json={"callsign": ""}).json()
        assert {p["id"]: p for p in m["participants"]}[p1]["callsign"] == "Alfa Medic"
        live = c.get(f"/api/missions/{m['id']}/live").json()
        assert {s["callsign"] for s in live["searchers"]} == {"Alfa Medic", "Drón"}
        alerts = c.get(f"/api/missions/{m['id']}/alerts").json()
        assert all("(" in a["display_name"] for a in alerts)  # "Alfa Medic (kovacs.peter)"


def test_migration_adds_columns(tmp_path) -> None:
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE mission (id INTEGER PRIMARY KEY, name VARCHAR(200), status VARCHAR(16), started_at INTEGER,
                              ended_at INTEGER, created_by VARCHAR(64), notes TEXT);
        CREATE TABLE participant (id INTEGER PRIMARY KEY, mission_id INTEGER, zello_username VARCHAR(100),
                                  display_name VARCHAR(200), color VARCHAR(16), team_id INTEGER);
        INSERT INTO mission VALUES (1, 'régi', 'closed', 1, 2, NULL, NULL);
        INSERT INTO participant VALUES (1, 1, 'anna', 'Anna', '#ff0000', NULL);
    """)
    con.commit()
    con.close()
    from app.db import init_engine, session_factory
    from app.models import Participant

    init_engine(f"sqlite:///{db}")
    with session_factory()() as s:
        p = s.get(Participant, 1)
        assert p.roles == "" and p.callsign is None


def test_doctor_outranks_medic() -> None:
    assert compute_callsigns([C(1, "Bravó", clean_roles(["medic", "doctor"]))]) == {1: "Bravó Doki"}
