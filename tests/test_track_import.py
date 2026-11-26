"""Utólagos GPX/FIT import."""

from __future__ import annotations

import io
import struct

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.track_import import TrackImportError, parse_fit, parse_gpx, parse_track_file, thin, RawPoint
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

FIT_EPOCH = 631065600
_CRC = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]


def _crc(data: bytes) -> int:
    c = 0
    for b in data:
        t = _CRC[c & 0xF]; c = (c >> 4) & 0x0FFF; c = c ^ t ^ _CRC[b & 0xF]
        t = _CRC[c & 0xF]; c = (c >> 4) & 0x0FFF; c = c ^ t ^ _CRC[(b >> 4) & 0xF]
    return c


def make_fit(points: list[tuple[int, float, float]]) -> bytes:
    """Minimális FIT: record (20) üzenetek timestamp + position_lat/long mezőkkel."""
    deg = 2**31 / 180.0
    body = bytes([0x40, 0, 0]) + struct.pack("<HB", 20, 3) + bytes([253, 4, 0x86, 0, 4, 0x85, 1, 4, 0x85])
    for ts, lat, lon in points:
        body += bytes([0x00]) + struct.pack("<Iii", ts - FIT_EPOCH, round(lat * deg), round(lon * deg))
    header = struct.pack("<BBHI4s", 14, 0x20, 2132, len(body), b".FIT")
    header += struct.pack("<H", _crc(header))
    data = header + body
    return data + struct.pack("<H", _crc(data))


def gpx(points: list[tuple[str, float, float]], ns: str = "http://www.topografix.com/GPX/1/1") -> bytes:
    pts = "".join(f'<trkpt lat="{la}" lon="{lo}"><ele>170</ele><time>{t}</time></trkpt>' for t, la, lo in points)
    return f'<?xml version="1.0"?><gpx xmlns="{ns}" version="1.1"><trk><trkseg>{pts}</trkseg></trk></gpx>'.encode()


def test_parse_gpx_11_and_10() -> None:
    for ns in ("http://www.topografix.com/GPX/1/1", "http://www.topografix.com/GPX/1/0"):
        p = parse_gpx(gpx([("2026-11-07T10:00:00Z", 47.65, 19.28), ("2026-11-07T10:00:10+01:00", 47.651, 19.281)], ns))
        assert [x.ts for x in p] == [1794045600, 1794042010]
        assert p[0].lat == 47.65 and p[0].ele == 170


def test_gpx_without_time_rejected() -> None:
    body = b'<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg><trkpt lat="47" lon="19"/></trkseg></trk></gpx>'
    with pytest.raises(TrackImportError, match="time"):
        parse_track_file("a.gpx", body)


def test_gpx_entities_rejected() -> None:
    with pytest.raises(TrackImportError):
        parse_gpx(b'<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY x "y">]><gpx>&x;</gpx>')


def test_parse_fit() -> None:
    data = make_fit([(1794045600, 47.65, 19.28), (1794045605, 47.6501, 19.2801)])
    p = parse_fit(data)
    assert [x.ts for x in p] == [1794045600, 1794045605]
    assert p[0].lat == pytest.approx(47.65, abs=1e-6) and p[1].lon == pytest.approx(19.2801, abs=1e-6)
    assert len(parse_track_file("activity.FIT", data)) == 2
    assert len(parse_track_file("noext", data)) == 2  # felismerés a fejlécből


def test_thin() -> None:
    pts = [RawPoint(t, 47.0, 19.0) for t in (10, 11, 12, 15, 15, 21, 3)]
    assert [p.ts for p in thin(pts)] == [3, 10, 15, 21]


def test_import_endpoint() -> None:
    import time

    app = create_app(make_settings(), MockZelloClient(n_searchers=2), start_background=False)
    H = {"X-Requested-With": "zello-sar"}
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        m = c.post("/api/missions", headers=H, json={"name": "Import", "participants": [{"zello_username": "kovacs.peter"}]}).json()
        now = int(time.time())
        pts = [(now - 3600, 47.64, 19.27)] + [(now + i * 5, 47.65 + i * 1e-4, 19.28) for i in range(20)]
        fit = make_fit(pts)
        pid = m["participants"][0]["id"]
        r = c.post(f"/api/missions/{m['id']}/tracks/import", headers=H,
                   data={"participant_id": str(pid)}, files={"file": ("a.fit", io.BytesIO(fit))})
        assert r.status_code == 201, r.text
        j = r.json()
        assert j["inserted"] == 20 and j["outside_mission_window"] == 1
        # újra ugyanaz → csak duplikátum
        r = c.post(f"/api/missions/{m['id']}/tracks/import", headers=H,
                   data={"participant_id": str(pid)}, files={"file": ("a.fit", io.BytesIO(fit))})
        assert r.json()["inserted"] == 0 and r.json()["duplicates"] == 20
        # új, nem Zellós személy GPX-szel
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731
        g = gpx([(iso(now + i * 10), 47.66, 19.29 + i * 1e-4) for i in range(10)])
        r = c.post(f"/api/missions/{m['id']}/tracks/import", headers=H,
                   data={"new_name": "Kutyás Kata"}, files={"file": ("k.gpx", io.BytesIO(g))})
        assert r.status_code == 201 and r.json()["participant"]["zello_username"] == "import:kutyás_kata"
        mm = c.get(f"/api/missions/{m['id']}").json()
        assert len(mm["participants"]) == 2
        tr = c.get(f"/api/missions/{m['id']}/tracks").json()["users"]
        assert len(tr["import:kutyás_kata"]) == 10
        # nem Zellós személyre nincs "nincs jelentés" riasztás
        alerts = c.get(f"/api/missions/{m['id']}/alerts").json()
        assert not any(a["username"].startswith("import:") for a in alerts)
        assert c.get(f"/api/missions/{m['id']}/coverage").json()["area_m2"] > 0
        # hibás fájl / hiányzó cél
        assert c.post(f"/api/missions/{m['id']}/tracks/import", headers=H, data={"participant_id": str(pid)},
                      files={"file": ("x.gpx", io.BytesIO(b"nem xml"))}).status_code == 400
        assert c.post(f"/api/missions/{m['id']}/tracks/import", headers=H,
                      files={"file": ("a.fit", io.BytesIO(fit))}).status_code == 400
