"""Irányítás: Zello Channel API kliens és a célpont-kiadás folyamata."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
import websockets
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.assignments import bearing_deg, build_text, compass, distance_m
from app.zello.dispatch import DispatchMessage, WsZelloDispatcher
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


class FakeZello:
    """Minimális Zello Channel API szerver a protokoll ellenőrzéséhez."""

    def __init__(self, *, password: str = "jo", locations: bool = True) -> None:
        self.password = password
        self.locations = locations
        self.received: list[dict] = []

    async def handler(self, ws) -> None:
        async for raw in ws:
            cmd = json.loads(raw)
            self.received.append(cmd)
            if cmd["command"] == "logon":
                if cmd.get("password") != self.password:
                    await ws.send(json.dumps({"seq": cmd["seq"], "error": "not authorized"}))
                    continue
                await ws.send(json.dumps({"seq": cmd["seq"], "success": True}))
                await ws.send(json.dumps({"command": "on_channel_status", "channel": cmd["channels"][0],
                                          "status": "online", "users_online": 3,
                                          "locations_supported": self.locations}))
            else:
                await ws.send(json.dumps({"seq": cmd["seq"], "success": cmd.get("for") != "nincs"}))


async def run_with_server(fake: FakeZello, coro_factory):
    async with websockets.serve(fake.handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        return await coro_factory(f"ws://127.0.0.1:{port}/ws/teszt")


async def test_ws_dispatch_protocol() -> None:
    fake = FakeZello()
    msgs = [DispatchMessage("anna", "menj ide", 47.65, 19.28, "PLS"), DispatchMessage("nincs", "x", 47.6, 19.2, "y")]
    res = await run_with_server(fake, lambda url: WsZelloDispatcher(url, "sar-api", "jo", timeout=3).send("Keresés", msgs))
    assert res[0].ok and res[0].location_sent and not res[1].ok and res[1].error
    logon = fake.received[0]
    assert logon["command"] == "logon" and logon["username"] == "sar-api" and logon["channels"] == ["Keresés"]
    loc = next(c for c in fake.received if c["command"] == "send_location")
    assert loc["for"] == "anna" and loc["latitude"] == 47.65 and loc["channel"] == "Keresés"
    txt = next(c for c in fake.received if c["command"] == "send_text_message")
    assert txt["for"] == "anna" and txt["text"] == "menj ide"
    assert len({c["seq"] for c in fake.received}) == len(fake.received)


async def test_ws_dispatch_auth_error_and_no_locations() -> None:
    res = await run_with_server(FakeZello(password="masik"),
                                lambda url: WsZelloDispatcher(url, "u", "jo", timeout=3).send(
                                    "K", [DispatchMessage("anna", "t", 1, 1, "a")]))
    assert not res[0].ok and "jelentkez" in res[0].error
    fake = FakeZello(locations=False)
    res = await run_with_server(fake, lambda url: WsZelloDispatcher(url, "u", "jo", timeout=3).send(
        "K", [DispatchMessage("anna", "t", 1, 1, "a")]))
    assert res[0].ok and not res[0].location_sent
    assert not any(c["command"] == "send_location" for c in fake.received)


async def test_ws_unreachable_server() -> None:
    res = await WsZelloDispatcher("ws://127.0.0.1:9/ws/x", "u", "p", timeout=1).send(
        "K", [DispatchMessage("anna", "t", 1, 1, "a")])
    assert not res[0].ok and res[0].error


def test_geo_helpers_and_text() -> None:
    assert distance_m(47.65, 19.28, 47.66, 19.28) == pytest.approx(1112, rel=0.01)
    assert compass(bearing_deg(47.65, 19.28, 47.66, 19.29)) == "ÉK"
    assert compass(bearing_deg(47.65, 19.28, 47.64, 19.28)) == "D"
    t = build_text(who="Alfa Medic", label="Nyom #2", lat=47.66, lon=19.29, note="patakmeder", w3w="a.b.c",
                   from_pos=(47.65, 19.28))
    assert "Alfa Medic" in t and "ÉK" in t and "///a.b.c" in t and "google.com/maps" in t and "patakmeder" in t


def test_assignment_flow_with_mock_arrival() -> None:
    class Clock:
        t = time.time()

        def __call__(self) -> float:
            return self.t

    clk = Clock()
    mock = MockZelloClient(n_searchers=3, clock=clk, speed_factor=20)
    with TestClient(create_app(make_settings(ZELLO_DISPATCH_CHANNEL="Keresés"), mock, start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        assert c.get("/api/status").json()["dispatch"]["enabled"] is True
        assert "Keresés" in c.get("/api/zello/channels").json()
        m = c.post("/api/missions", headers=H, json={
            "name": "Irányítás", "teams": [{"name": "Alfa"}],
            "participants": [{"zello_username": "kovacs.peter"}, {"zello_username": "nagy.anna"}]}).json()
        team = m["teams"][0]["id"]
        p1, p2 = m["participants"]
        c.patch(f"/api/participants/{p1['id']}", headers=H, json={"team_id": team, "roles": ["medic"]})
        clk.t += 30
        asyncio.run(c.app.state.poller.poll_once())
        pos = c.get(f"/api/missions/{m['id']}/live").json()["searchers"][0]["last"]
        tgt = (pos["lat"] + 0.0004, pos["lon"] + 0.0004)  # ~55 m ÉK-re

        r = c.post(f"/api/missions/{m['id']}/assignments", headers=H,
                   json={"team_ids": [team], "participant_ids": [p2["id"]], "lat": tgt[0], "lon": tgt[1],
                         "label": "Nyom #1", "note": "fehér kabát"})
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["channel"] == "Keresés" and len(body["assignments"]) == 2
        a1 = next(a for a in body["assignments"] if a["participant_id"] == p1["id"])
        assert a1["sent_via_zello"] and "Alfa Medic" in a1["text"] and "Nyom #1" in a1["text"]
        sent = c.app.state.dispatcher.sent
        assert {msg.username for _, msg in sent} == {"kovacs.peter", "nagy.anna"}

        # a szimulált kereső elindul a cél felé, és megérkezik
        for _ in range(4):
            clk.t += 30
            asyncio.run(c.app.state.poller.poll_once())
        live = c.get(f"/api/missions/{m['id']}/live").json()
        st = {a["participant_id"]: a["status"] for a in live["assignments"]}
        assert st[p1["id"]] == "arrived"

        # új cél → a régi aktív feladat visszavonódik; visszavonás
        r = c.post(f"/api/missions/{m['id']}/assignments", headers=H,
                   json={"participant_ids": [p2["id"]], "lat": 47.6, "lon": 19.2, "label": "Másik"}).json()
        aid = r["assignments"][0]["id"]
        assert c.post(f"/api/assignments/{aid}/cancel", headers=H).json()["status"] == "cancelled"
        assert c.post(f"/api/missions/{m['id']}/assignments", headers=H,
                      json={"participant_ids": [], "lat": 1, "lon": 1}).status_code == 400


def test_no_channel_gives_fallback_error() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(n_searchers=1), start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        m = c.post("/api/missions", headers=H, json={"name": "x", "participants": [{"zello_username": "kovacs.peter"}]}).json()
        r = c.post(f"/api/missions/{m['id']}/assignments", headers=H,
                   json={"participant_ids": [m["participants"][0]["id"]], "lat": 47.65, "lon": 19.28}).json()
        a = r["assignments"][0]
        assert not a["sent_via_zello"] and "csatorna" in a["send_error"] and "google.com/maps" in a["text"]
        # bevetésenként beállítható csatorna
        c.patch(f"/api/missions/{m['id']}", headers=H, json={"dispatch_channel": "Keresés"})
        r = c.post(f"/api/missions/{m['id']}/assignments", headers=H,
                   json={"participant_ids": [m["participants"][0]["id"]], "lat": 47.65, "lon": 19.28}).json()
        assert r["assignments"][0]["sent_via_zello"]


def test_dispatch_text_has_navigation_links_for_any_phone() -> None:
    """#7: ne csak Google Maps – w3w link, Android geo:, iPhone Apple Térképek."""
    from app.services.assignments import nav_links

    t = build_text(who="Alfa 2", label="Cél", lat=47.651, lon=19.281, note=None, w3w="megsóz.hűtőgép.tehát",
                   from_pos=None)
    assert "https://w3w.co/" in t and "geo:47.651000,19.281000" in t
    assert "https://maps.apple.com/?daddr=47.651000,19.281000" in t and "google.com/maps" in t
    links = nav_links(47.651, 19.281)
    assert "w3w" not in links and links["geo"].startswith("geo:")
    assert nav_links(1, 2, "a.b.c")["w3w"] == "https://w3w.co/a.b.c"
