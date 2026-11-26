"""Zello hitelesítési folyamat mockolt HTTP-vel (respx)."""

from __future__ import annotations

import logging
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from app.zello.errors import ZelloAuthError, ZelloHistoryUnavailable
from app.zello.http_client import HttpZelloClient, compute_api_mac

BASE = "https://testnet.zellowork.com"


def make_client() -> HttpZelloClient:
    return HttpZelloClient(BASE, "admin", "titkos-jelszo", "API-KEY")


LOC = {
    "username": "anna", "displayName": "Anna", "latitude": 47.65, "longitude": 19.28, "speed": 3.2,
    "heading": 90, "altitude": 170, "batteryLevel": 80, "accuracy": 8, "status": "online",
    "lastReport": 1_700_000_100, "lastReportDelay": 5,
}


@respx.mock
async def test_login_sends_hmac_and_uses_sid() -> None:
    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "TOK", "sid": "SID1"})
    auth = respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})
    loc = respx.get(f"{BASE}/location/get").respond(
        json={"status": "OK", "code": "200", "total": 1, "returned": 1, "locations": [LOC]}
    )
    c = make_client()
    locs = await c.get_locations()

    assert len(locs) == 1 and locs[0].username == "anna" and locs[0].battery_level == 80
    req = auth.calls.last.request
    assert req.url.params["sid"] == "SID1"
    form = parse_qs(req.content.decode())
    assert form["username"] == ["admin"]
    assert form["password"] == ["titkos-jelszo"]
    assert form["api_mac"] == [compute_api_mac("API-KEY", "admin", "TOK")]
    assert "api_key" not in form
    params = loc.calls.last.request.url.params
    assert params["sid"] == "SID1" and params["filter"] == "none"
    logout = respx.get(f"{BASE}/user/logout").respond(json={"status": "OK", "code": "200"})
    await c.close()
    assert logout.called


@respx.mock
async def test_failed_auth_fetches_new_token_each_time() -> None:
    tok = respx.get(f"{BASE}/user/gettoken").mock(
        side_effect=[
            httpx.Response(200, json={"status": "OK", "code": "200", "token": "T1", "sid": "S1"}),
            httpx.Response(200, json={"status": "OK", "code": "200", "token": "T2", "sid": "S2"}),
        ]
    )
    respx.post(f"{BASE}/user/auth").respond(json={"status": "Invalid username or password", "code": "303"})
    c = make_client()
    with pytest.raises(ZelloAuthError) as ei:
        await c.get_locations()
    assert ei.value.code == "303" and "jelszó" in str(ei.value)
    with pytest.raises(ZelloAuthError):
        await c.get_locations()
    assert tok.call_count == 2  # minden próbálkozás új tokennel


@respx.mock
async def test_expired_session_reauthenticates_once() -> None:
    respx.get(f"{BASE}/user/gettoken").mock(
        side_effect=[
            httpx.Response(200, json={"status": "OK", "code": "200", "token": "T1", "sid": "OLD"}),
            httpx.Response(200, json={"status": "OK", "code": "200", "token": "T2", "sid": "NEW"}),
        ]
    )
    auth = respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})

    def loc_handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["sid"] == "OLD":
            return httpx.Response(200, json={"status": "Unauthorized", "code": "301"})
        return httpx.Response(200, json={"status": "OK", "code": "200", "total": 1, "returned": 1, "locations": [LOC]})

    respx.get(f"{BASE}/location/get").mock(side_effect=loc_handler)
    c = make_client()
    locs = await c.get_locations()
    assert len(locs) == 1
    assert auth.call_count == 2


@respx.mock
async def test_error_codes_have_meaningful_messages() -> None:
    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "T", "sid": "S"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "API not configured", "code": "614"})
    with pytest.raises(ZelloAuthError) as ei:
        await make_client().get_locations()
    assert "API-kulcs" in str(ei.value)


@respx.mock
async def test_history_unavailable_is_reported_not_crash() -> None:
    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "T", "sid": "S"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})
    respx.get(url__regex=rf"{BASE}/location/getuser/.*/history").respond(json={"status": "Bad request", "code": "400"})
    with pytest.raises(ZelloHistoryUnavailable):
        await make_client().get_user_history("anna", 1, 2)


@respx.mock
async def test_history_pagination() -> None:
    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "T", "sid": "S"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})

    def handler(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params["start"])
        n = 100 if start == 0 else 30
        recs = [{"latitude": 47.6, "longitude": 19.2, "lastReport": 1000 + start + i, "accuracy": 5} for i in range(n)]
        return httpx.Response(200, json={"status": "OK", "code": "200", "total": 130, "returned": n, "locations": recs})

    route = respx.get(f"{BASE}/location/getuser/anna/history").mock(side_effect=handler)
    locs = await make_client().get_user_history("anna", 1000, 2000)
    assert len(locs) == 130 and all(l.username == "anna" for l in locs)
    assert route.call_count == 2


@respx.mock
async def test_logout_and_no_secrets_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "TOKSECRET", "sid": "SIDSECRET"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})
    respx.get(f"{BASE}/location/get").respond(json={"status": "OK", "code": "200", "total": 0, "returned": 0, "locations": []})
    logout = respx.get(f"{BASE}/user/logout").respond(json={"status": "OK", "code": "200"})
    c = make_client()
    await c.get_locations()
    await c.close()
    assert logout.called and logout.calls.last.request.url.params["sid"] == "SIDSECRET"
    for secret in ("titkos-jelszo", "API-KEY", "SIDSECRET", "TOKSECRET"):
        assert secret not in caplog.text


@respx.mock
async def test_history_unknown_user_is_not_history_unavailable() -> None:
    from app.zello.errors import ZelloError

    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "T", "sid": "S"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})
    respx.get(url__regex=rf"{BASE}/location/getuser/.*/history").respond(json={"status": "Not found", "code": "404"})
    with pytest.raises(ZelloError) as ei:
        await make_client().get_user_history("nincs", 1, 2)
    assert not isinstance(ei.value, ZelloHistoryUnavailable)


@respx.mock
async def test_zello_check_cli_no_secrets(capsys: pytest.CaptureFixture[str]) -> None:
    from app.cli import zello_check
    from tests.conftest import make_settings

    b = "https://veresote.zellowork.com"
    respx.get(f"{b}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "T", "sid": "SIDSECRET"})
    respx.post(f"{b}/user/auth").respond(json={"status": "OK", "code": "200"})
    respx.get(url__regex=rf"{b}/user/get/.*").respond(json={"status": "OK", "code": "200",
                                                             "users": [{"name": "sar-api"}, {"name": "anna"}]})
    respx.get(url__regex=rf"{b}/channel/get/.*").respond(json={"status": "OK", "code": "200",
                                                                "channels": [{"name": "Keresés"}]})
    respx.get(f"{b}/location/get").respond(json={"status": "OK", "code": "200", "total": 0, "returned": 0,
                                                  "locations": []})
    respx.get(url__regex=rf"{b}/location/getuser/.*").respond(json={"status": "Bad request", "code": "400"})
    respx.post(f"{b}/history/getmetadata").respond(json={"status": "OK", "code": "200", "total": 0, "returned": 0,
                                                          "messages": []})
    respx.get(f"{b}/user/logout").respond(json={"status": "OK", "code": "200"})
    s = make_settings(MOCK_MODE=False, ZELLO_NETWORK="veresote", ZELLO_USERNAME="sar-api",
                      ZELLO_PASSWORD="PWSECRET", ZELLO_API_KEY="KEYSECRET", ZELLO_DISPATCH_CHANNEL="Keresés")
    assert await zello_check(s) == 0
    out = capsys.readouterr().out
    assert "Bejelentkezés sikeres" in out and "„Keresés” létezik" in out
    for secret in ("PWSECRET", "KEYSECRET", "SIDSECRET"):
        assert secret not in out


@respx.mock
async def test_create_user_sends_md5_password_add_only_and_channel() -> None:
    """#6: user/save (add=true, MD5-jelszó) + user/addto/{csatorna} login[]=..."""
    import hashlib

    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "TOK", "sid": "SID1"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})
    save = respx.post(f"{BASE}/user/save").respond(json={"status": "OK", "code": "200"})
    addto = respx.post(f"{BASE}/user/addto/Keres%C3%A9s").respond(json={"status": "OK", "code": "200"})
    c = make_client()
    await c.create_user("kovacs.janos", "abcd-efgh-jkmn", full_name="Kovács János", channels=("Keresés",))
    form = parse_qs(save.calls.last.request.content.decode())
    assert form["name"] == ["kovacs.janos"] and form["add"] == ["true"] and form["admin"] == ["false"]
    assert form["password"] == [hashlib.md5(b"abcd-efgh-jkmn").hexdigest()]
    assert "abcd-efgh-jkmn" not in save.calls.last.request.content.decode()
    assert save.calls.last.request.url.params["sid"] == "SID1"
    assert parse_qs(addto.calls.last.request.content.decode()) == {"login[]": ["kovacs.janos"]}

    respx.post(f"{BASE}/user/save").respond(json={"status": "Resource already exists", "code": "405"})
    from app.zello.errors import ZelloError

    with pytest.raises(ZelloError) as ei:
        await c.create_user("kovacs.janos", "x")
    assert ei.value.code == "405"
