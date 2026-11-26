"""Fix pontok (Műveletirányítás, elsősegélypont, melegedő…)."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from app.main import create_app
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}


def test_pois_crud_and_export() -> None:
    with TestClient(create_app(make_settings(), MockZelloClient(n_searchers=2), start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        kinds = {k["key"]: k for k in c.get("/api/status").json()["poi_kinds"]}
        assert kinds["command"]["label"] == "Műveletirányítás" and kinds["command"]["unique"]
        assert {"firstaid", "wc", "rest", "warming", "pls", "clue", "hlz"} <= set(kinds)
        m = c.post("/api/missions", headers=H, json={"name": "Pontok"}).json()
        mid = m["id"]
        r = c.post(f"/api/missions/{mid}/pois", headers=H, json={"kind": "command", "lat": 47.65, "lon": 19.28})
        assert r.status_code == 201 and r.json()["name"] == "Műveletirányítás"
        cmd = r.json()["id"]
        assert c.post(f"/api/missions/{mid}/pois", headers=H,
                      json={"kind": "command", "lat": 47.66, "lon": 19.29}).status_code == 409
        c.post(f"/api/missions/{mid}/pois", headers=H, json={"kind": "warming", "name": "Melegedő <b>sátor</b>",
                                                               "lat": 47.651, "lon": 19.281, "note": "tea, takaró"})
        wc = c.post(f"/api/missions/{mid}/pois", headers=H, json={"kind": "wc", "lat": 47.652, "lon": 19.282}).json()
        assert c.post(f"/api/missions/{mid}/pois", headers=H, json={"kind": "bomb", "lat": 1, "lon": 1}).status_code == 422
        assert c.post(f"/api/missions/{mid}/pois", headers=H, json={"kind": "wc", "lat": 91, "lon": 1}).status_code == 422
        moved = c.patch(f"/api/pois/{cmd}", headers=H, json={"lat": 47.655, "lon": 19.285}).json()
        assert (moved["lat"], moved["lon"]) == (47.655, 19.285)
        assert c.delete(f"/api/pois/{wc['id']}", headers=H).status_code == 200
        assert len(c.get(f"/api/missions/{mid}").json()["pois"]) == 2

        fc = json.loads(c.get(f"/api/missions/{mid}/export.geojson").content)
        pts = [f for f in fc["features"] if f["properties"]["kind"] == "poi"]
        assert {p["properties"]["title"] for p in pts} == {"Műveletirányítás", "Melegedő <b>sátor</b>"}
        assert pts[0]["geometry"]["type"] == "Point" and pts[0]["properties"]["class"] == "Marker"
        gpx = ET.fromstring(c.get(f"/api/missions/{mid}/export.gpx").content)
        ns = "{http://www.topografix.com/GPX/1/1}"
        assert len(gpx.findall(f"{ns}wpt")) == 2
        assert list(gpx)[1].tag == f"{ns}wpt"  # a GPX séma szerint a wpt a trk előtt áll
        kml = ET.fromstring(c.get(f"/api/missions/{mid}/export.kml").content)
        kns = "{http://www.opengis.net/kml/2.2}"
        folders = {f.findtext(f"{kns}name"): f for f in kml.iter(f"{kns}Folder")}
        assert len(folders["Pontok"].findall(f"{kns}Placemark")) == 2

        # bevetés törlése a pontokat is viszi
        assert c.delete(f"/api/missions/{mid}", headers=H).status_code == 200
        from app.db import session_factory
        from app.models import Poi

        with session_factory()() as s:
            assert s.query(Poi).count() == 0


def test_clue_sheet_found_by_time_note_and_photos() -> None:
    """#2: nyom lerakásakor adatlap (ki, mikor, megjegyzés) és fotók; exportban is megjelenik."""
    import io

    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.zello.mock import MockZelloClient
    from tests.conftest import make_settings

    H = {"X-Requested-With": "zello-sar"}
    jpg = b"\xff\xd8\xff\xe0" + b"\x00" * 100
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        mid = c.post("/api/missions", headers=H, json={"name": "Isaszeg"}).json()["id"]
        r = c.post(f"/api/missions/{mid}/pois", headers=H, json={
            "kind": "clue", "name": "Kék sapka", "lat": 47.6, "lon": 19.4, "found_by": "Alfa 2",
            "found_at": 1_794_000_000, "note": "érintetlenül hagyva"})
        assert r.status_code == 201
        x = r.json()
        assert x["found_by"] == "Alfa 2" and x["found_at"] == 1_794_000_000 and x["photos"] == []
        up = c.post(f"/api/pois/{x['id']}/photos", headers=H, files={"file": ("f.jpg", io.BytesIO(jpg), "image/jpeg")})
        assert up.status_code == 201
        bad = c.post(f"/api/pois/{x['id']}/photos", headers=H,
                     files={"file": ("f.jpg", io.BytesIO(b"<html>"), "image/jpeg")})
        assert bad.status_code == 400
        pid = up.json()["id"]
        ph = c.get(f"/api/pois/{x['id']}/photos/{pid}")
        assert ph.status_code == 200 and ph.content == jpg and ph.headers["content-type"] == "image/jpeg"
        m = c.get(f"/api/missions/{mid}").json()
        assert next(p for p in m["pois"] if p["id"] == x["id"])["photos"] == [pid]
        # szerkesztés
        c.patch(f"/api/pois/{x['id']}", headers=H, json={"found_by": "Bravó 1", "note": ""})
        gj = c.get(f"/api/missions/{mid}/export.geojson").text
        assert "Találta: Bravó 1" in gj and "1 fotó" in gj
        log = c.get(f"/api/missions/{mid}/log").json()
        assert any("találta: Alfa 2" in (e.get("text") or "") for e in log.get("items", log if isinstance(log, list) else []))
        assert c.delete(f"/api/pois/{x['id']}/photos/{pid}", headers=H).status_code == 200
        # bevetés törlésével a fotók is törlődnek
        up2 = c.post(f"/api/pois/{x['id']}/photos", headers=H, files={"file": ("f.jpg", io.BytesIO(jpg), "image/jpeg")})
        assert c.delete(f"/api/missions/{mid}", headers=H).status_code == 200
        assert c.get(f"/api/pois/{x['id']}/photos/{up2.json()['id']}").status_code == 404
