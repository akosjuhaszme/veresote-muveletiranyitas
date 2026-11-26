"""what3words integráció."""

from __future__ import annotations

import pytest
import respx
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.w3w import HttpW3WClient, MockW3WClient, W3WError, normalize_words
from app.zello.mock import MockZelloClient
from tests.conftest import STRONG_ADMIN_PASSWORD, make_settings

BASE = "https://api.what3words.com/v3"
ADDR = {
    "country": "HU",
    "square": {"southwest": {"lng": 19.279985, "lat": 47.649987}, "northeast": {"lng": 19.280025, "lat": 47.650014}},
    "nearestPlace": "Veresegyház, Pest",
    "coordinates": {"lng": 19.280005, "lat": 47.65},
    "words": "filled.count.soap",
    "language": "en",
    "locale": None,
    "map": "https://w3w.co/filled.count.soap",
}


@pytest.mark.parametrize("raw", ["///filled.count.soap", "filled.count.soap", " Filled.Count.Soap ", "///körte.alma.szilva"])
def test_normalize_ok(raw: str) -> None:
    assert normalize_words(raw).count(".") == 2


@pytest.mark.parametrize("raw", ["filled.count", "a.b.c.d", "fill3d.count.soap", "filled count soap", "../../etc", ""])
def test_normalize_rejects(raw: str) -> None:
    with pytest.raises(W3WError):
        normalize_words(raw)


@respx.mock
async def test_to_words_key_in_header_not_url() -> None:
    route = respx.get(f"{BASE}/convert-to-3wa").respond(json=ADDR)
    c = HttpW3WClient("SECRETKEY")
    a = await c.to_words(47.65, 19.28)
    assert a.words == "filled.count.soap" and a.lat == 47.65 and a.square["north"] == 47.650014
    req = route.calls.last.request
    assert req.headers["x-api-key"] == "SECRETKEY"
    assert "SECRETKEY" not in str(req.url)
    assert req.url.params["coordinates"] == "47.650000,19.280000"
    await c.to_words(47.65, 19.28)  # cache
    assert route.call_count == 1
    await c.close()


@respx.mock
async def test_to_coords_and_errors() -> None:
    respx.get(f"{BASE}/convert-to-coordinates").respond(json=ADDR)
    c = HttpW3WClient("k")
    a = await c.to_coords("///Filled.Count.Soap")
    assert (a.lat, a.lon) == (47.65, 19.280005)
    respx.get(f"{BASE}/convert-to-3wa").respond(402, json={"error": {"code": "SomethingNew", "message": "x"}})
    with pytest.raises(W3WError) as ei:
        await c.to_words(1, 1)
    assert ei.value.code == "402" and "díjcsomag" in str(ei.value)


@respx.mock
async def test_bad_words_from_api() -> None:
    respx.get(f"{BASE}/convert-to-coordinates").respond(
        400, json={"error": {"code": "BadWords", "message": "Invalid or non-existent 3 word address"}})
    with pytest.raises(W3WError) as ei:
        await HttpW3WClient("k").to_coords("nem.letezo.cim")
    assert ei.value.code == "BadWords"


async def test_mock_roundtrip_and_marked() -> None:
    m = MockW3WClient()
    a = await m.to_words(47.65, 19.28)
    assert a.mock and a.words.count(".") == 2
    b = await m.to_coords(a.words)
    assert abs(b.lat - 47.65) < 3e-5 and abs(b.lon - 19.28) < 5e-5


def test_api_endpoints() -> None:
    app = create_app(make_settings(), MockZelloClient(), start_background=False)
    with TestClient(app) as c:
        assert c.get("/api/w3w/to-words?lat=47.65&lon=19.28").status_code == 401
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        assert c.get("/api/w3w/status").json() == {"enabled": True, "mock": True}
        a = c.get("/api/w3w/to-words?lat=47.65&lon=19.28").json()
        assert c.get(f"/api/w3w/to-coords?words=///{a['words']}").status_code == 200
        assert c.get("/api/w3w/to-coords?words=rossz").status_code == 400
        assert c.get("/api/w3w/to-words?lat=95&lon=19").status_code == 422
        ok = c.get("/api/w3w/grid?south=47.6500&west=19.2800&north=47.6502&east=19.2803")
        assert ok.status_code == 200 and ok.json()["lines"]
        assert c.get("/api/w3w/grid?south=47.6&west=19.2&north=47.7&east=19.3").status_code == 400


def test_disabled_without_key_in_production() -> None:
    s = make_settings(MOCK_MODE=False, ZELLO_NETWORK="x", ZELLO_USERNAME="u", ZELLO_PASSWORD="p", ZELLO_API_KEY="k")
    app = create_app(s, MockZelloClient(), start_background=False)
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": STRONG_ADMIN_PASSWORD})
        assert c.get("/api/w3w/status").json()["enabled"] is False
        assert c.get("/api/w3w/to-words?lat=47.65&lon=19.28").status_code == 404


@respx.mock
async def test_language_fallback_to_english() -> None:
    def handler(request):
        import httpx

        if request.url.params["language"] == "hu":
            return httpx.Response(400, json={"error": {"code": "BadLanguage", "message": "x"}})
        return httpx.Response(200, json=ADDR)

    route = respx.get(f"{BASE}/convert-to-3wa").mock(side_effect=handler)
    c = HttpW3WClient("k", language="hu")
    assert (await c.to_words(47.65, 19.28)).words == "filled.count.soap"
    assert route.calls.last.request.url.params["language"] == "en"


@respx.mock
async def test_default_language_is_hungarian() -> None:
    route = respx.get(f"{BASE}/convert-to-3wa").respond(json=ADDR | {"words": "rámegy.közelgő.hasad", "language": "hu"})
    a = await HttpW3WClient("k").to_words(47.65, 19.28)
    assert route.calls.last.request.url.params["language"] == "hu"
    assert a.words == "rámegy.közelgő.hasad"


@respx.mock
async def test_autosuggest_http_params_and_parse() -> None:
    route = respx.get(f"{BASE}/autosuggest").respond(json={"suggestions": [
        {"country": "HU", "nearestPlace": "Veresegyház, Pest", "words": "megsóz.hűtőgép.tehát",
         "distanceToFocusKm": 0.4, "rank": 1, "language": "hu"},
        {"country": "HU", "nearestPlace": "Gödöllő, Pest", "words": "megsóz.hűtőgép.teher",
         "distanceToFocusKm": 9.0, "rank": 2, "language": "hu"}]})
    c = HttpW3WClient("k")
    out = await c.autosuggest("///Megsóz.Hűtőgép.teh", focus=(47.6565, 19.2847))
    assert [s.words for s in out] == ["megsóz.hűtőgép.tehát", "megsóz.hűtőgép.teher"]
    assert out[0].distance_km == 0.4 and out[0].nearest_place.startswith("Veresegyház")
    p = route.calls.last.request.url.params
    assert p["input"] == "megsóz.hűtőgép.teh" and p["focus"] == "47.656500,19.284700"
    assert p["language"] == "hu" and p["n-results"] == "5"
    with pytest.raises(W3WError):
        await c.autosuggest("csak.ketszo")
    await c.close()


def test_suggest_endpoint_with_mock_finds_misheard_address() -> None:
    app = create_app(make_settings(), MockZelloClient(), start_background=False)
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        words = c.get("/api/w3w/to-words?lat=47.65&lon=19.28").json()["words"]
        a, b, w3 = words.split(".")
        misheard = f"{a}.{b}.{w3[:-1]}x" if len(w3) > 2 else f"{a}.{b}.{w3}"
        r = c.get(f"/api/w3w/suggest?q={misheard}&lat=47.65&lon=19.28")
        assert r.status_code == 200
        assert words in [s["words"] for s in r.json()["suggestions"]]
        assert c.get("/api/w3w/suggest?q=csak.ketszo").status_code == 400
