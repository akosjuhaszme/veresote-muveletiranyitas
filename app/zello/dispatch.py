"""Irányítás: szöveges és helyszín-üzenet küldése egy-egy keresőnek Zellón.

Zello Channel API (WebSocket, https://github.com/zelloptt/zello-channel-api/blob/master/API.md):
  * URL: ``wss://zellowork.io/ws/{hálózat}``
  * ``logon`` (username, password, channels) → ``on_channel_status`` (online, locations_supported)
  * ``send_location`` / ``send_text_message`` a ``for`` mezővel → csak a címzett kapja meg.

Küldésenként új kapcsolat épül, majd bezárul – így nincs mit életben tartani.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict, dataclass
from typing import Any, Protocol

log = logging.getLogger(__name__)


@dataclass
class DispatchMessage:
    username: str
    text: str
    lat: float
    lon: float
    address: str  # a helyszín-üzenet felirata


@dataclass
class DispatchResult:
    username: str
    ok: bool
    location_sent: bool = False
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class DispatchError(Exception):
    pass


ERRORS_HU = {
    "not authorized": "A Zello fiók nem jelentkezhetett be (felhasználónév/jelszó, vagy nincs tagja a csatornának).",
    "channel is not ready": "A csatorna nem elérhető.",
    "channels limit exceeded": "Túl sok csatorna.",
    "not enough params": "Hiányzó paraméter.",
}


class Dispatcher(Protocol):
    async def send(self, channel: str, messages: list[DispatchMessage]) -> list[DispatchResult]: ...


class WsZelloDispatcher:
    def __init__(self, url: str, username: str, password: str, *, timeout: float = 15.0) -> None:
        self._url = url
        self._username = username
        self._password = password
        self._timeout = timeout

    async def send(self, channel: str, messages: list[DispatchMessage]) -> list[DispatchResult]:
        try:
            return await asyncio.wait_for(self._send(channel, messages), timeout=self._timeout + 5 * len(messages))
        except (TimeoutError, OSError, DispatchError) as exc:
            msg = str(exc) or "időtúllépés a Zello kapcsolatban"
            log.warning("Zello irányítás sikertelen: %s", msg)
            return [DispatchResult(m.username, False, error=msg) for m in messages]
        except Exception as exc:  # noqa: BLE001 – a websockets kivételei
            log.warning("Zello irányítás sikertelen: %s", type(exc).__name__)
            return [DispatchResult(m.username, False, error=f"Zello kapcsolódási hiba ({type(exc).__name__})")
                    for m in messages]

    async def _send(self, channel: str, messages: list[DispatchMessage]) -> list[DispatchResult]:
        import websockets

        async with websockets.connect(self._url, open_timeout=self._timeout, max_size=2**20) as ws:
            seq = 0
            pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
            channel_status: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()

            async def reader() -> None:
                async for raw in ws:
                    if not isinstance(raw, str):
                        continue  # hang-adat stb.
                    try:
                        ev = json.loads(raw)
                    except ValueError:
                        continue
                    if "seq" in ev and ev["seq"] in pending and not pending[ev["seq"]].done():
                        pending[ev["seq"]].set_result(ev)
                    elif ev.get("command") == "on_channel_status" and ev.get("channel") == channel:
                        if not channel_status.done() and ev.get("status") == "online":
                            channel_status.set_result(ev)

            async def call(cmd: dict[str, Any]) -> dict[str, Any]:
                nonlocal seq
                seq += 1
                cmd["seq"] = seq
                fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
                pending[seq] = fut
                await ws.send(json.dumps(cmd))
                return await asyncio.wait_for(fut, timeout=self._timeout)

            task = asyncio.create_task(reader())
            try:
                resp = await call({"command": "logon", "username": self._username, "password": self._password,
                                   "channels": [channel], "platform_name": "VeresÖTE Műveletirányítás"})
                if not resp.get("success"):
                    err = str(resp.get("error", "ismeretlen hiba"))
                    raise DispatchError(ERRORS_HU.get(err, f"Zello bejelentkezési hiba: {err}"))
                try:
                    status = await asyncio.wait_for(channel_status, timeout=self._timeout)
                except TimeoutError as exc:
                    raise DispatchError(f"A(z) „{channel}” csatorna nem lett elérhető "
                                        "(létezik? tagja az app fiókja?)") from exc
                can_loc = bool(status.get("locations_supported", True))
                results: list[DispatchResult] = []
                for m in messages:
                    r = DispatchResult(m.username, False)
                    if can_loc:
                        lr = await call({"command": "send_location", "channel": channel, "for": m.username,
                                         "latitude": m.lat, "longitude": m.lon, "accuracy": 5,
                                         "formatted_address": m.address[:200]})
                        r.location_sent = bool(lr.get("success"))
                    tr = await call({"command": "send_text_message", "channel": channel, "for": m.username,
                                     "text": m.text[:4000]})
                    r.ok = bool(tr.get("success"))
                    if not r.ok:
                        err = str(tr.get("error", "ismeretlen hiba"))
                        r.error = ERRORS_HU.get(err, f"Zello hiba: {err}")
                    results.append(r)
                log.info("Zello irányítás: %d/%d üzenet elküldve (csatorna: %s)",
                         sum(r.ok for r in results), len(results), channel)
                return results
            finally:
                task.cancel()


class MockDispatcher:
    """Fejlesztéshez: az üzeneteket eltárolja, és a szimulált keresőt a cél felé indítja."""

    def __init__(self, mock_client: Any | None = None) -> None:
        self.sent: list[tuple[str, DispatchMessage]] = []
        self._mock = mock_client

    async def send(self, channel: str, messages: list[DispatchMessage]) -> list[DispatchResult]:
        out = []
        for m in messages:
            self.sent.append((channel, m))
            if self._mock is not None and hasattr(self._mock, "set_target"):
                self._mock.set_target(m.username, m.lat, m.lon)
            out.append(DispatchResult(m.username, True, location_sent=True))
        log.info("MOCK irányítás: %d üzenet (csatorna: %s)", len(messages), channel)
        return out


def create_dispatcher(settings: Any, zello_client: Any) -> Dispatcher | None:
    if settings.mock_mode:
        return MockDispatcher(zello_client)
    if not settings.zello_network:
        return None
    url = settings.zello_ws_url or f"wss://zellowork.io/ws/{settings.zello_network}"
    return WsZelloDispatcher(url, settings.zello_username, settings.zello_password.get_secret_value())
