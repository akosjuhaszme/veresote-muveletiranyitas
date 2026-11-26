"""Drón: élőkép (MediaMTX hitelesítés, állapot, HLS-proxy) és repülési napló import."""

from __future__ import annotations

import io
import time

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.track_import import parse_csv, parse_kml_track
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}
KEY = "titkos-dron-kulcs-123"


def app_with(key: str = KEY):  # type: ignore[no-untyped-def]
    return create_app(make_settings(DRONE_STREAM_KEY=key, MEDIAMTX_HLS_URL="http://mtx:8888",
                                    MEDIAMTX_API_URL="http://mtx:9997", DRONE_RTMP_HINT="rtmp://192.168.1.20:1935"),
                      MockZelloClient(n_searchers=1), start_background=False)


def auth_call(c: TestClient, body: dict, headers: dict | None = None) -> int:
    return c.post("/internal/mediamtx-auth", json=body, headers=headers or {}).status_code


def test_mediamtx_auth_rules() -> None:
    with TestClient(app_with(), client=("172.18.0.5", 40000)) as c:
        assert auth_call(c, {"action": "publish", "path": "drone", "password": KEY, "protocol": "rtmp"}) == 200
        assert auth_call(c, {"action": "publish", "path": "drone", "password": "rossz", "protocol": "rtmp"}) == 401
        assert auth_call(c, {"action": "publish", "path": "masik", "password": KEY, "protocol": "rtmp"}) == 401
        assert auth_call(c, {"action": "read", "path": "drone", "protocol": "hls"}) == 200
        assert auth_call(c, {"action": "read", "path": "drone", "protocol": "rtmp"}) == 403  # RTMP-olvasás tiltva
        assert auth_call(c, {"action": "api"}) == 200
        assert auth_call(c, {"action": "playback", "path": "drone"}) == 403
        # proxyn / tunnelen át érkező hívás: tilos
        for h in ({"X-Forwarded-For": "1.2.3.4"}, {"CF-Connecting-IP": "1.2.3.4"}):
            assert auth_call(c, {"action": "publish", "path": "drone", "password": KEY}, h) == 403
    with TestClient(app_with(), client=("8.8.8.8", 40000)) as c:  # nyilvános IP-ről: tilos
        assert auth_call(c, {"action": "publish", "path": "drone", "password": KEY}) == 403
    with TestClient(app_with(key=""), client=("172.18.0.5", 40000)) as c:  # kikapcsolva
        assert auth_call(c, {"action": "publish", "path": "drone", "password": ""}) == 403


@respx.mock
def test_status_and_hls_proxy() -> None:
    respx.get("http://mtx:9997/v3/paths/get/drone").respond(json={"name": "drone", "ready": True,
                                                                   "readyTime": "2026-11-08T12:00:00Z",
                                                                   "tracks": ["H264"], "readers": []})
    respx.get("http://mtx:8888/drone/index.m3u8").respond(
        content=b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nvideo1_stream.m3u8\n",
        headers={"content-type": "application/vnd.apple.mpegurl"})
    seg = respx.get("http://mtx:8888/drone/abc_seg3.mp4").respond(content=b"\x00\x01segment")
    with TestClient(app_with()) as c:
        assert c.get("/api/drone/status").status_code == 401
        assert c.get("/api/drone/hls/index.m3u8").status_code == 401
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        st = c.get("/api/drone/status").json()
        assert st["enabled"] and st["live"] and st["rtmp_hint"] == "rtmp://192.168.1.20:1935"
        assert "kulcs" not in str(st) and KEY not in str(st)  # a kulcs sosem megy a böngészőnek
        r = c.get("/api/drone/hls/index.m3u8")
        assert r.status_code == 200 and b"#EXTM3U" in r.content and r.headers["cache-control"] == "no-store"
        r = c.get("/api/drone/hls/abc_seg3.mp4?_HLS_msn=3")
        assert r.content == b"\x00\x01segment" and seg.calls.last.request.url.params["_HLS_msn"] == "3"
        assert c.get("/api/drone/hls/..%2F..%2Fetc%2Fpasswd").status_code in (400, 404)
        assert c.get("/api/drone/hls/a/b/c.mp4").status_code == 400


def test_status_when_disabled_and_mediamtx_down() -> None:
    with TestClient(app_with(key="")) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        assert c.get("/api/drone/status").json() == {"enabled": False, "live": False}
    with TestClient(app_with()) as c, respx.mock:
        import httpx

        respx.get("http://mtx:9997/v3/paths/get/drone").mock(side_effect=httpx.ConnectError("x"))
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        st = c.get("/api/drone/status").json()
        assert st["enabled"] and not st["live"] and "MediaMTX" in st["error"]


AIRDATA = (
    "time(millisecond),datetime(utc),latitude,longitude,height_above_takeoff(feet),altitude(m)\n"
    "0,{d0},47.650000,19.280000,0,150\n"
    "100,{d1},0,0,0,0\n"
    "5000,{d2},47.650500,19.281000,160,190\n"
    "10000,{d3},47.651000,19.282000,160,190\n"
)


def test_parse_csv_airdata_and_dji_local() -> None:
    t0 = 1794045600  # 2026-11-07 10:00:00 UTC
    fmt = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))  # noqa: E731
    pts = parse_csv(AIRDATA.format(d0=fmt(t0), d1=fmt(t0), d2=fmt(t0 + 5), d3=fmt(t0 + 10)).encode())
    assert [p.ts for p in pts] == [t0, t0 + 5, t0 + 10] and pts[1].lat == 47.6505
    dji = ("CUSTOM.date [local],CUSTOM.updateTime [local],OSD.latitude,OSD.longitude\n"
           "11/7/2026,11:00:00.10 AM,47.65,19.28\n").encode()
    p = parse_csv(dji)
    assert p and p[0].ts == t0  # Budapest (UTC+1) helyi idő → UTC
    with pytest.raises(ValueError):
        parse_csv(b"a,b,c\n1,2,3\n")


def test_parse_kml_gx_track() -> None:
    kml = b"""<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">
    <Document><Placemark><gx:Track>
      <when>2026-11-07T10:00:00Z</when><when>2026-11-07T10:00:05Z</when>
      <gx:coord>19.28 47.65 150</gx:coord><gx:coord>19.281 47.6505 160</gx:coord>
    </gx:Track></Placemark></Document></kml>"""
    pts = parse_kml_track(kml)
    assert len(pts) == 2 and pts[1].lon == 19.281 and pts[1].ele == 160
    with pytest.raises(ValueError):
        parse_kml_track(b'<kml xmlns="http://www.opengis.net/kml/2.2"><Placemark><LineString><coordinates>19,47 19.1,47.1</coordinates></LineString></Placemark></kml>')


def test_drone_import_wider_coverage() -> None:
    with TestClient(app_with()) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        m = c.post("/api/missions", headers=H, json={"name": "Drón", "participants": [{"zello_username": "kovacs.peter"}]}).json()
        now = int(time.time())
        fmt = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))  # noqa: E731
        rows = "".join(f"{i},{fmt(now + i * 5)},{47.65 + i * 0.0002:.6f},19.280000,160,190\n" for i in range(20))
        csv = "time(millisecond),datetime(utc),latitude,longitude,height_above_takeoff(feet),altitude(m)\n" + rows
        r = c.post(f"/api/missions/{m['id']}/tracks/import", headers=H, data={"drone": "true", "new_name": "Lito X1"},
                   files={"file": ("flight.csv", io.BytesIO(csv.encode()))})
        assert r.status_code == 201, r.text
        assert r.json()["participant"]["zello_username"] == "import:dron:lito_x1" and r.json()["inserted"] == 20
        mm = c.get(f"/api/missions/{m['id']}").json()
        d = next(p for p in mm["participants"] if p["zello_username"].startswith("import:dron:"))
        assert d["roles"] == ["drone"] and "Lito X1" in d["display_name"]
        area_drone = c.get(f"/api/missions/{m['id']}/coverage").json()["area_m2"]
        # ugyanaz az útvonal gyalogos importként: keskenyebb sáv
        r = c.post(f"/api/missions/{m['id']}/tracks/import", headers=H, data={"new_name": "Gyalog"},
                   files={"file": ("flight.csv", io.BytesIO(csv.replace("19.280000", "19.300000").encode()))})
        cov = c.get(f"/api/missions/{m['id']}/coverage").json()["area_m2"]
        walk = cov - area_drone
        assert area_drone > 1.8 * walk  # 30 m vs 3 m puffer
        assert not any(a["username"].startswith("import:") for a in c.get(f"/api/missions/{m['id']}/alerts").json())


@respx.mock
def test_pilot_streams_fixed_link_auth_and_pilot_page() -> None:
    app = create_app(make_settings(DRONE_LIVE_ENABLED=True, MEDIAMTX_HLS_URL="http://mtx:8888",
                                   MEDIAMTX_API_URL="http://mtx:9997"),
                     MockZelloClient(n_searchers=1), start_background=False)
    live = {"items": []}
    respx.get("http://mtx:9997/v3/paths/list").mock(side_effect=lambda req: httpx.Response(200, json=live))
    with TestClient(app, client=("172.18.0.5", 40000)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        x = c.post("/api/drone/streams", headers=H, json={"name": "Kereső 7 – Lito X1",
                                                           "zello_username": "kiss.mate"}).json()
        assert x["path"].startswith("d-") and "<szerver-címe>" in x["rtmp_url"]
        # szervercím (admin) – a link követi, a kulcs/útvonal állandó
        assert c.put("/api/drone/config", headers=H, json={"rtmp_base": "rtmp://192.168.1.20:1935"}).status_code == 200
        assert c.put("/api/drone/config", headers=H, json={"rtmp_base": "http://rossz"}).status_code == 400
        st = c.get("/api/drone/streams").json()
        s1 = next(s for s in st["streams"] if s["id"] == x["id"])
        assert s1["rtmp_url"].startswith("rtmp://192.168.1.20:1935/" + x["path"] + "?user=drone&pass=")
        key = s1["rtmp_url"].rsplit("pass=", 1)[1]

        # MediaMTX: csak a saját kulccsal adhat, csak ismert útvonalra
        assert auth_call(c, {"action": "publish", "path": x["path"], "password": key}) == 200
        assert auth_call(c, {"action": "publish", "path": x["path"], "password": "rossz"}) == 401
        assert auth_call(c, {"action": "publish", "path": "d-ismeretlen1", "password": key}) == 401
        assert auth_call(c, {"action": "publish", "path": "drone", "password": ""}) == 401  # nincs régi kulcs
        assert auth_call(c, {"action": "read", "path": x["path"], "protocol": "hls"}) == 200

        # pilóta-oldal belépés nélkül
        token = s1["pilot_path"].rsplit("/", 1)[1]
        if True:  # külön, bejelentkezés nélküli kliens (a lifespan nem indul újra)
            anon = TestClient(app)
            assert anon.get(s1["pilot_path"]).status_code == 200
            p = anon.get(f"/api/pilot/{token}").json()
            assert p["rtmp_url"] == s1["rtmp_url"] and p["live"] is False
            assert anon.get("/api/pilot/rossz-token-xxxxxxxxxxxxxxxx").status_code == 404
            assert anon.get("/api/drone/streams").status_code == 401

        live["items"] = [{"name": x["path"], "ready": True, "readyTime": "2026-11-14T09:00:00Z"}]
        assert next(s for s in c.get("/api/drone/streams").json()["streams"] if s["id"] == x["id"])["live"]
        seg = respx.get(f"http://mtx:8888/{x['path']}/index.m3u8").respond(text="#EXTM3U")
        assert c.get(f"/api/drone/live/{x['path']}/index.m3u8").status_code == 200 and seg.called
        assert c.get("/api/drone/live/d-nincsilyen/index.m3u8").status_code == 404

        # új kulcs: a régi kulcs és pilóta-link megszűnik
        n = c.post(f"/api/drone/streams/{x['id']}/new-key", headers=H).json()
        assert auth_call(c, {"action": "publish", "path": x["path"], "password": key}) == 401
        if True:
            anon = TestClient(app)
            assert anon.get(f"/api/pilot/{token}").status_code == 404
            assert anon.get(f"/api/pilot/{n['pilot_path'].rsplit('/', 1)[1]}").status_code == 200
