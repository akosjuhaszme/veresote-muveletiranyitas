"""Rádiónapló: Zello előzmények, hanganyag, átírás, idővonal, törlés."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient

from app.main import create_app
from app.zello.base import parse_history_messages
from app.zello.http_client import HttpZelloClient
from app.zello.mock import MockZelloClient
from tests.conftest import make_settings

H = {"X-Requested-With": "zello-sar"}
BASE = "https://testnet.zellowork.com"


def test_parse_documented_fields() -> None:
    msgs = parse_history_messages({"messages": [
        {"id": 5634258, "type": "voice", "ts": 1418834000, "sender": "anna", "author_full_name": "Kereső 2",
         "recipient": "Keresés", "recipient_type": "channel", "media_key": "k1", "duration": 3200,
         "channel_users": ["anna", "bela"], "transcription": "megvan a nyom", "transcription_inaccurate": "yes"},
        {"id": 5634255, "type": "call_alert", "ts": 1418833000, "sender": "bela", "recipient": "anna",
         "recipient_type": "user", "text": "Zello me!"},
        {"type": "voice"},  # hibás: kimarad
    ]})
    assert len(msgs) == 2
    v = msgs[0]
    assert v.id == "5634258" and v.duration_ms == 3200 and v.transcription == "megvan a nyom"
    assert v.transcription_inaccurate and v.channel_users == ("anna", "bela") and v.sender_name == "Kereső 2"
    assert msgs[1].text == "Zello me!" and msgs[1].transcription is None


@respx.mock
async def test_http_history_and_media_long_poll() -> None:
    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "T", "sid": "S"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})
    meta = respx.post(f"{BASE}/history/getmetadata").respond(json={
        "status": "OK", "code": "200", "total": 1, "returned": 1,
        "messages": [{"id": 1, "type": "voice", "ts": 100, "sender": "anna", "media_key": "mk/1"}]})
    media = respx.get(f"{BASE}/history/getmedia/key/mk%2F1").mock(side_effect=[
        httpx.Response(200, json={"status": "Waiting", "code": "200", "type": "voice", "progress": 0}),
        httpx.Response(200, json={"status": "OK", "code": "200", "type": "voice",
                                  "url": "https://mesh.zellowork.com/media/x.mp3", "expires": 9}),
    ])
    respx.get("https://mesh.zellowork.com/media/x.mp3").respond(content=b"ID3fake")
    c = HttpZelloClient(BASE, "admin", "pw", "key")
    msgs = await c.get_message_history(50, 150)
    assert len(msgs) == 1
    q = meta.calls.last.request.url.params
    assert q["sid"] == "S" and q["start_ts"] == "50" and q["sort_order"] == "asc"
    data, ext = await c.get_media("mk/1")
    assert data == b"ID3fake" and ext == "mp3" and media.call_count == 2


class FakeTranscriber:
    name = "whisper"

    async def transcribe(self, path: Path) -> str:
        assert path.is_file()
        return "saját átirat"


def make(tmp_path: Path, clk):  # type: ignore[no-untyped-def]
    mock = MockZelloClient(n_searchers=3, clock=clk)
    app = create_app(make_settings(AUDIO_DIR=str(tmp_path / "audio"), ZELLO_DISPATCH_CHANNEL="Keresés"), mock,
                     start_background=False)
    return app, mock


def test_sync_timeline_audio_and_deletion(tmp_path: Path) -> None:
    class Clock:
        t = time.time()

        def __call__(self) -> float:
            return self.t

    clk = Clock()
    app, mock = make(tmp_path, clk)
    with TestClient(app) as c:
        app.state.poller.transcriber = FakeTranscriber()
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        m = c.post("/api/missions", headers=H, json={"name": "Napló", "participants": [
            {"zello_username": "kovacs.peter"}, {"zello_username": "nagy.anna"}, {"zello_username": "szabo.gabor"}]}).json()
        # a bevetés 22 perce indult; a szimulált rádióforgalom azóta folyik
        from app.db import session_factory as sf
        from app.models import Mission

        start = int(time.time()) - 1300
        with sf()() as s:
            s.get(Mission, m["id"]).started_at = start
            s.commit()
        mock._t0 = start - 1
        clk.t = time.time()
        c.post(f"/api/missions/{m['id']}/pois", headers=H, json={"kind": "command", "lat": 47.65, "lon": 19.28})
        c.post(f"/api/missions/{m['id']}/log/note", headers=H, json={"text": "Bejelentő telefonon: piros kabát"})

        r = c.post(f"/api/missions/{m['id']}/radio/sync", headers=H).json()
        # a kézi frissítés gyors: legfeljebb 5 hang, a többit a háttérfolyamat tölti le
        assert r["available"] and r["new_messages"] >= 7 and r["downloaded"] == 5
        assert r["pending_audio"] == r["new_messages"] - 5
        c.portal.call(app.state.poller.radio_once)
        r2 = c.post(f"/api/missions/{m['id']}/radio/sync", headers=H).json()
        assert r2["new_messages"] == 0 and r2["pending_audio"] == 0  # nincs duplikálás, minden hang megvan

        log = c.get(f"/api/missions/{m['id']}/log").json()["items"]
        assert [i["ts"] for i in log] == sorted(i["ts"] for i in log)
        kinds = {i["kind"] for i in log}
        assert kinds == {"radio", "event"}
        radio = [i for i in log if i["kind"] == "radio"]
        assert all(i["to"] == "#Keresés" for i in radio)
        assert {i["transcript_source"] for i in radio} == {"zello", "whisper"}
        assert any(i["type"] == "note" for i in log) and any(i["type"] == "poi_add" for i in log)
        assert c.get(f"/api/missions/{m['id']}/log?types=radio&q=saját%20átirat").json()["items"]

        rid = radio[0]["id"]
        a = c.get(f"/api/radio/{rid}/audio")
        assert a.status_code == 200 and a.headers["content-type"] == "audio/wav" and a.content[:4] == b"RIFF"
        csv = c.get(f"/api/missions/{m['id']}/log.csv").text
        assert "Rádió" in csv and "gépi átirat" in csv and "piros kabát" in csv

        # útvonal-bejárás ellen
        from app.db import session_factory
        from app.models import RadioMessage

        with session_factory()() as s:
            rm = s.get(RadioMessage, rid)
            rm.audio_file = "../../../etc/passwd"
            s.commit()
        assert c.get(f"/api/radio/{rid}/audio").status_code == 404

        adir = tmp_path / "audio" / str(m["id"])
        assert adir.is_dir() and any(adir.iterdir())
        c.post(f"/api/missions/{m['id']}/close", headers=H)
        assert c.delete(f"/api/missions/{m['id']}", headers=H).status_code == 200
        assert not adir.exists()  # a hanganyag is törlődik


def test_relevance_filter_only_mission_channel() -> None:
    from app.services.radiolog import _relevant
    from app.zello.base import ZelloHistoryMessage as M

    parts, chans = {"anna"}, {"Keresés"}
    assert _relevant(M("1", "voice", 1, "anna", recipient="Keresés", recipient_type="channel"), parts, chans, "app")
    assert not _relevant(M("2", "voice", 1, "anna", recipient="Magán", recipient_type="channel",
                           channel_users=("anna",)), parts, chans, "app")
    assert _relevant(M("3", "voice", 1, "bela", recipient="anna", recipient_type="user"), parts, chans, "app")
    assert not _relevant(M("4", "voice", 1, "bela", recipient="cecil", recipient_type="user"), parts, chans, "app")
    # ha nincs irányítási csatorna: a résztvevőket érintő csatornaforgalom
    assert _relevant(M("5", "voice", 1, "x", recipient="Bármi", recipient_type="channel", channel_users=("anna",)),
                     parts, set(), "app")


def test_purge_removes_audio(tmp_path: Path, db, mission) -> None:
    from app.services.retention import purge_expired

    d = tmp_path / str(mission.id)
    d.mkdir()
    (d / "x.mp3").write_bytes(b"x")
    mission.status, mission.ended_at = "closed", mission.started_at + 10
    db.commit()
    assert purge_expired(db, 90, now=mission.ended_at + 91 * 86400, audio_dir=str(tmp_path)) == 1
    assert not d.exists()


def test_parse_location_and_text_messages() -> None:
    msgs = parse_history_messages({"messages": [
        {"id": "1", "type": "send_location", "ts": 100, "sender": "anna", "recipient": "Keresés",
         "recipient_type": "channel", "rgl": "Fő utca 1., Veresegyház", "channel_users": []},
        {"id": "2", "type": "text_message", "ts": 101, "sender": "bela", "recipient": "anna",
         "recipient_type": "user", "text": "Megvan a nyom", "rgl": None},
    ]})
    assert msgs[0].type == "send_location" and msgs[0].text == "Fő utca 1., Veresegyház"
    assert msgs[1].text == "Megvan a nyom"


@respx.mock
async def test_get_media_accepts_in_progress_codes() -> None:
    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "T", "sid": "S"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})
    media = respx.get(f"{BASE}/history/getmedia/key/k").mock(side_effect=[
        httpx.Response(200, json={"status": "Waiting", "code": "201", "type": "voice", "progress": 2}),
        httpx.Response(200, json={"status": "Working", "code": "202", "type": "voice", "progress": 50}),
        httpx.Response(200, json={"status": "OK", "code": "200", "type": "voice",
                                  "url": "https://mesh.zellowork.com/media/y.mp3"}),
    ])
    respx.get("https://mesh.zellowork.com/media/y.mp3").respond(content=b"ID3")
    import app.zello.http_client as hc

    orig = hc.asyncio.sleep

    async def fast(_s):  # ne várjunk a teszten
        await orig(0)

    hc.asyncio.sleep = fast
    try:
        data, _ = await HttpZelloClient(BASE, "admin", "pw", "key").get_media("k")
    finally:
        hc.asyncio.sleep = orig
    assert data == b"ID3" and media.call_count == 3


async def test_late_zello_transcript_is_picked_up(db, mission, tmp_path: Path) -> None:
    from app.models import RadioMessage
    from app.services.radiolog import sync_radio
    from app.zello.base import ZelloHistoryMessage as M

    class Client:
        def __init__(self) -> None:
            self.text: str | None = None

        async def get_message_history(self, start: int, end: int):
            return [M("77", "voice", mission.started_at + 5, "anna", recipient="bela", recipient_type="user",
                      media_key="mk", transcription=self.text)]

        async def get_media(self, key: str, **_kw):
            return b"x", "mp3"

    cl = Client()
    kw = dict(audio_root=str(tmp_path), app_user="app", default_channel="", transcriber=None)
    r1 = await sync_radio(db, cl, mission, **kw)
    assert r1.new_messages == 1 and db.query(RadioMessage).one().transcript_status == "pending"
    cl.text = "megtaláltuk"  # a Zello átirata csak később készül el
    r2 = await sync_radio(db, cl, mission, **kw)
    rm = db.query(RadioMessage).one()
    assert r2.new_messages == 0 and rm.transcript == "megtaláltuk" and rm.transcript_source == "zello"


def test_poll_is_not_blocked_by_radio_and_close_is_fast(tmp_path: Path) -> None:
    """A pozíció-lekérés nem tölt le hangot; a lezárás csak a listát kéri le, a hang a háttérben jön."""
    calls = {"media": 0}
    mock = MockZelloClient(n_searchers=3)
    orig = mock.get_media

    async def counting(key: str, **kw):
        calls["media"] += 1
        return await orig(key, **kw)

    mock.get_media = counting  # type: ignore[method-assign]
    app = create_app(make_settings(AUDIO_DIR=str(tmp_path / "a"), ZELLO_DISPATCH_CHANNEL="Keresés"), mock,
                     start_background=False)
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        m = c.post("/api/missions", headers=H, json={"name": "x", "participants": [{"zello_username": "kovacs.peter"}]}).json()
        from app.db import session_factory as sf
        from app.models import Mission

        with sf()() as s:
            s.get(Mission, m["id"]).started_at = int(time.time()) - 1300
            s.commit()
        mock._t0 = time.time() - 1301
        c.portal.call(app.state.poller.poll_once)
        assert calls["media"] == 0
        c.post(f"/api/missions/{m['id']}/close", headers=H)
        assert calls["media"] == 0 and m["id"] in app.state.poller._radio_queue
        c.portal.call(app.state.poller.radio_once)
        assert calls["media"] >= 7 and m["id"] not in app.state.poller._radio_queue


def test_log_csv_uses_hungarian_time(tmp_path: Path) -> None:
    app = create_app(make_settings(AUDIO_DIR=str(tmp_path / "a")), MockZelloClient(n_searchers=1), start_background=False)
    with TestClient(app) as c:
        c.post("/api/auth/login", json={"username": "admin", "password": "admin-jelszo"})
        m = c.post("/api/missions", headers=H, json={"name": "tz"}).json()
        from datetime import datetime
        from zoneinfo import ZoneInfo

        csv = c.get(f"/api/missions/{m['id']}/log.csv").text
        expect = datetime.fromtimestamp(m["started_at"], ZoneInfo("Europe/Budapest")).strftime("%Y-%m-%d %H:%M")
        assert "magyar idő" in csv and expect in csv


async def test_audio_download_gives_up_after_max_attempts(db, mission, tmp_path: Path) -> None:
    from app.models import RadioMessage
    from app.services.radiolog import MAX_AUDIO_ATTEMPTS, sync_radio
    from app.zello.base import ZelloHistoryMessage as M
    from app.zello.errors import ZelloConnectionError

    class Client:
        calls = 0

        async def get_message_history(self, start: int, end: int):
            return [M("9", "voice", mission.started_at + 5, "anna", recipient="bela", recipient_type="user",
                      media_key="mk")]

        async def get_media(self, key: str, **_kw):
            Client.calls += 1
            raise ZelloConnectionError("letöltési hiba (HTTP 403)", "history/getmedia")

    kw = dict(audio_root=str(tmp_path), app_user="app", default_channel="", transcriber=None)
    for _ in range(MAX_AUDIO_ATTEMPTS + 4):
        r = await sync_radio(db, Client(), mission, **kw)
    rm = db.query(RadioMessage).one()
    assert Client.calls == MAX_AUDIO_ATTEMPTS  # nem próbálkozik a végtelenségig
    assert rm.audio_attempts == MAX_AUDIO_ATTEMPTS and "403" in rm.audio_error
    assert r.pending_audio == 0 and r.failed_audio == 1


@respx.mock
async def test_media_on_own_host_is_fetched_with_sid_but_foreign_host_never_gets_it() -> None:
    respx.get(f"{BASE}/user/gettoken").respond(json={"status": "OK", "code": "200", "token": "T", "sid": "SIDX"})
    respx.post(f"{BASE}/user/auth").respond(json={"status": "OK", "code": "200"})
    respx.get(f"{BASE}/history/getmedia/key/own").respond(json={
        "status": "OK", "code": "200", "type": "voice", "url": f"{BASE}/media/abc/def.mp3"})
    respx.get(f"{BASE}/history/getmedia/key/cdn").respond(json={
        "status": "OK", "code": "200", "type": "voice", "url": "https://cdn.example.net/x.mp3"})

    def own(request: httpx.Request) -> httpx.Response:  # a valós Zello viselkedése: sid nélkül 403
        if request.url.params.get("sid") != "SIDX":
            return httpx.Response(403, content=b"Not authorized")
        return httpx.Response(200, content=b"MP3DATA", headers={"content-type": "audio/mpeg"})

    own_route = respx.get(f"{BASE}/media/abc/def.mp3").mock(side_effect=own)
    cdn_route = respx.get("https://cdn.example.net/x.mp3").respond(content=b"CDN")
    c = HttpZelloClient(BASE, "admin", "pw", "key")
    data, ext = await c.get_media("own")
    assert data == b"MP3DATA" and ext == "mp3" and own_route.calls.last.request.url.params["sid"] == "SIDX"
    data, _ = await c.get_media("cdn")
    req = cdn_route.calls.last.request
    assert data == b"CDN" and "sid" not in str(req.url) and "SIDX" not in str(req.headers)
