"""Több párhuzamos aktív bevetés: külön pollozás, átfedő résztvevő figyelmeztetése."""

from __future__ import annotations

import asyncio
import time

from fastapi.testclient import TestClient

from app.main import create_app
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


def test_two_active_missions_poll_separately_and_warn_on_overlap() -> None:
    clk = {"t": time.time() - 1800}
    mock = MockZelloClient(n_searchers=4, clock=lambda: clk["t"])
    with TestClient(create_app(make_settings(), mock, start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        users = [x.username for x in mock._searchers]
        a, b, shared = users[0], users[1], users[2]
        m1 = c.post("/api/missions", headers=H, json={"name": "Őrbottyán", "participants": [
            {"zello_username": a, "display_name": a}, {"zello_username": shared, "display_name": shared}]})
        m2 = c.post("/api/missions", headers=H, json={"name": "Erdőkertes", "participants": [
            {"zello_username": b, "display_name": b}, {"zello_username": shared, "display_name": shared}]})
        assert m1.status_code == 201 and m2.status_code == 201
        id1, id2 = m1.json()["id"], m2.json()["id"]
        actives = [m for m in c.get("/api/missions").json() if m["status"] == "active"]
        assert {m["id"] for m in actives} == {id1, id2}

        total = 0
        for step in range(1, 11):  # a szimulátor órája a bevetések indítása után jár
            clk["t"] = time.time() + step * 30
            total += asyncio.run(c.app.state.poller.poll_once())
        assert total > 0
        t1 = set(c.get(f"/api/missions/{id1}/tracks").json()["users"])
        t2 = set(c.get(f"/api/missions/{id2}/tracks").json()["users"])
        assert a in t1 and b not in t1
        assert b in t2 and a not in t2
        assert shared in t1 and shared in t2

        al1 = c.get(f"/api/missions/{id1}/alerts").json()
        ov = [x for x in al1 if x["kind"] == "overlap"]
        assert len(ov) == 1 and ov[0]["username"] == shared and "Erdőkertes" in ov[0]["message"]

        # lezárás után megszűnik a figyelmeztetés
        assert c.post(f"/api/missions/{id2}/close", headers=H).status_code == 200
        assert not [x for x in c.get(f"/api/missions/{id1}/alerts").json() if x["kind"] == "overlap"]
