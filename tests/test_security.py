"""Biztonsági ellenőrzések."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import create_app
from app.services.sector_import import SectorImportError, parse_sector_file
from app.zello.mock import MockZelloClient
from tests.conftest import STRONG_ADMIN_PASSWORD, STRONG_SECRET_KEY, make_settings


@pytest.fixture
def client():
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        yield c


def test_security_headers_and_no_openapi(client) -> None:
    r = client.get("/login")
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "'unsafe-eval'" not in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404


def test_all_api_routes_require_login(client) -> None:
    for path in ("/api/status", "/api/missions", "/api/missions/1", "/api/missions/1/tracks",
                 "/api/missions/1/export.geojson", "/api/zello/users", "/api/mock/sectors"):
        assert client.get(path).status_code == 401, path


def test_session_cookie_flags() -> None:
    with TestClient(create_app(make_settings(COOKIE_SECURE=True), MockZelloClient(), start_background=False),
                    base_url="https://testserver") as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": STRONG_ADMIN_PASSWORD})
        cookie = r.headers["set-cookie"].lower()
        assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie


def test_login_throttle(client) -> None:
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": "admin", "password": "rossz"}).status_code == 401
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
    assert r.status_code == 429


def test_production_config_requires_secret_and_valid_network() -> None:
    base = dict(MOCK_MODE=False, ZELLO_USERNAME="u", ZELLO_PASSWORD="p", ZELLO_API_KEY="k", SECRET_KEY="")
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        make_settings(**base, ZELLO_NETWORK="veresote")
    with pytest.raises(ValidationError, match="ZELLO_NETWORK"):
        make_settings(**(base | {"SECRET_KEY": STRONG_SECRET_KEY}), ZELLO_NETWORK="evil.com/x#")
    s = make_settings(**(base | {"SECRET_KEY": STRONG_SECRET_KEY}), ZELLO_NETWORK="veresote")
    assert s.zello_base_url == "https://veresote.zellowork.com"
    assert "p" not in repr(s.zello_password) and "k" not in str(s.zello_api_key)


def test_kml_entities_rejected() -> None:
    evil = b'<?xml version="1.0"?><!DOCTYPE kml [<!ENTITY x SYSTEM "file:///etc/passwd">]><kml>&x;</kml>'
    with pytest.raises(SectorImportError):
        parse_sector_file("evil.kml", evil)


def test_cf_connecting_ip_only_when_enabled() -> None:
    for trust, expect_blocked in ((False, True), (True, False)):
        s = make_settings(TRUST_CF_CONNECTING_IP=trust)
        with TestClient(create_app(s, MockZelloClient(), start_background=False)) as c:
            from app.auth import throttle

            throttle._fails.clear()
            for i in range(5):
                c.post("/api/auth/login", json={"username": "x", "password": "rossz"},
                       headers={"CF-Connecting-IP": f"10.0.0.{i}"})
            r = c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"},
                       headers={"CF-Connecting-IP": "10.0.0.99"})
            assert (r.status_code == 429) is expect_blocked


def test_csp_allows_only_configured_basemap_hosts() -> None:
    s = make_settings(BASEMAPS="lechner_2025", ORTHO_WMS_URL="https://wms.example.hu/geoserver/wms",
                      ORTHO_WMS_LAYERS="orto",
                      EXTRA_BASEMAPS='[{"name":"Saját","type":"xyz","url":"https://tiles.example.eu/{z}/{x}/{y}.jpg"}]')
    with TestClient(create_app(s, MockZelloClient(), start_background=False)) as c:
        csp = c.get("/login").headers["content-security-policy"]
        for host in ("server.arcgisonline.com", "inspire.lechnerkozpont.hu", "wms.example.hu", "tiles.example.eu"):
            assert f"https://{host}" in csp
        assert "tiles.maps.eox.at" not in csp and "{extra_img}" not in csp
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        maps = c.get("/api/status").json()["config"]["basemaps"]
        assert [m["key"] for m in maps] == ["lechner_2025", "extra0", "ortho_wms"]
        assert maps[0]["type"] == "wms" and "CC BY 4.0" in maps[0]["attribution"]


def test_basemap_config_errors_are_clear() -> None:
    import pytest
    from pydantic import ValidationError

    for kw, msg in (({"BASEMAPS": "nincs_ilyen"}, "Ismeretlen alaptérkép-kulcs"),
                    ({"EXTRA_BASEMAPS": '[{"name":"x","type":"xyz","url":"http://nem-https.hu/{z}"}]'}, "https"),
                    ({"EXTRA_BASEMAPS": "nem json"}, "JSON")):
        with pytest.raises(ValidationError, match=msg):
            make_settings(**kw)


def test_password_change_invalidates_other_sessions() -> None:
    from fastapi.testclient import TestClient

    from app.auth import hash_password
    from app.db import session_factory
    from app.main import create_app
    from app.models import AppUser
    from app.zello.mock import MockZelloClient
    from tests.conftest import STRONG_ADMIN_PASSWORD, STRONG_SECRET_KEY, make_settings

    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        assert c.get("/api/missions").status_code == 200
        with session_factory()() as db:
            u = db.query(AppUser).filter_by(username="admin").one()
            u.password_hash = hash_password("uj-jelszo-123")
            db.commit()
        assert c.get("/api/missions").status_code == 401


def test_oversized_request_and_utf16_doctype_rejected() -> None:
    import pytest
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services.track_import import TrackImportError, parse_gpx
    from app.zello.mock import MockZelloClient
    from tests.conftest import STRONG_ADMIN_PASSWORD, STRONG_SECRET_KEY, make_settings

    evil = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE gpx [<!ENTITY a "x">]><gpx>&a;</gpx>'
    with pytest.raises(TrackImportError):
        parse_gpx("﻿".encode("utf-16-le") + evil.encode("utf-16-le"))
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        r = c.post("/api/auth/login", content=b"x", headers={"Content-Length": str(40 * 1024 * 1024)})
        assert r.status_code == 413


def test_sector_vertex_limit() -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.zello.mock import MockZelloClient
    from tests.conftest import STRONG_ADMIN_PASSWORD, STRONG_SECRET_KEY, make_settings

    import math
    n = 25_000
    ring = [[19.28 + 0.01 * math.cos(2 * math.pi * i / n), 47.65 + 0.01 * math.sin(2 * math.pi * i / n)]
            for i in range(n)]
    ring.append(ring[0])
    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        mid = c.post("/api/missions", headers={"X-Requested-With": "zello-sar"}, json={"name": "x"}).json()["id"]
        r = c.post(f"/api/missions/{mid}/sectors", headers={"X-Requested-With": "zello-sar"},
                   json={"name": "S", "geometry": {"type": "Polygon", "coordinates": [ring]}})
        assert r.status_code == 400 and "részletes" in r.text


def test_help_pages_public_and_csp_safe() -> None:
    import re
    from pathlib import Path

    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.zello.mock import MockZelloClient
    from tests.conftest import STRONG_ADMIN_PASSWORD, STRONG_SECRET_KEY, make_settings

    with TestClient(create_app(make_settings(), MockZelloClient(), start_background=False)) as c:
        for p in ("/static/help/kezikonyv.html", "/static/help/kereso.html", "/static/help/adatvedelem.html",
                  "/static/help/help.css"):
            assert c.get(p).status_code == 200, p
    for f in Path("app/static/help").glob("*.html"):
        html = f.read_text(encoding="utf-8")
        assert "javascript:" not in html and not re.search(r"<script>(?!</script>)", html), f  # CSP: nincs inline JS
        assert not re.search(r"\son[a-z]+=", html), f


def test_low_resolution_basemaps_have_sharp_zoom() -> None:
    """#10: a kis felbontású rétegek jelzik, meddig élesek (a felület e fölött figyelmeztet)."""
    from app.services.basemaps import resolve_basemaps

    bm = {b["key"]: b for b in resolve_basemaps("lechner_2025,lechner_2023,s2cloudless_2024,esri_clarity")}
    assert bm["lechner_2025"]["sharp_zoom"] == 16 and "áttekintéshez" in bm["lechner_2025"]["name"]
    assert bm["s2cloudless_2024"]["sharp_zoom"] == 14
    assert "sharp_zoom" not in bm["esri_clarity"]


def test_csp_allows_esri_tilemap_lookup() -> None:
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.zello.mock import MockZelloClient
    from tests.conftest import make_settings

    with TestClient(create_app(make_settings(BASEMAPS="esri_clarity"), MockZelloClient(), start_background=False)) as c:
        csp = c.get("/login").headers["content-security-policy"]
    connect = next(p for p in csp.split(";") if p.strip().startswith("connect-src"))
    assert "https://server.arcgisonline.com" in connect and "https://clarity.maptiles.arcgis.com" in connect
    assert "openstreetmap" not in connect  # csak az Esri tilemap API-ja
