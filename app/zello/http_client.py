"""Valós Zello Work API kliens (httpx, async).

Hitelesítés (https://zellowork.com/api.htm):
  1. ``GET /user/gettoken`` → ``token``, ``sid``
  2. ``POST /user/auth?sid={sid}`` form: ``username``, ``password`` (plaintext, TLS-en),
     ``api_mac`` = hex(HMAC-SHA256(api_key, username + ":" + token))

Sikertelen auth után a token érvénytelen, ezért minden próbálkozás új gettoken-nel indul.
A sid-et minden hívásnál GET paraméterként küldjük; 301/305 válasz esetén egyszer
automatikusan újra bejelentkezünk és megismételjük a hívást.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.zello.base import (
    ZelloHistoryMessage,
    ZelloLocation,
    ZelloUser,
    parse_channels,
    parse_history,
    parse_history_messages,
    parse_locations,
    parse_users,
)
from app.zello.errors import ZelloAuthError, ZelloConnectionError, ZelloError, ZelloHistoryUnavailable

log = logging.getLogger(__name__)
# A httpx INFO szinten a teljes URL-t naplózná (benne a sid-del) – ezt itt mindig letiltjuk.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

PAGE_SIZE = 100
MAX_PAGES = 200  # védőkorlát végtelen lapozás ellen


def compute_api_mac(api_key: str, username: str, token: str) -> str:
    """Kisbetűs hex HMAC-SHA256(api_key, username + ":" + token)."""
    msg = f"{username.strip()}:{token}".encode()
    return hmac.new(api_key.encode(), msg, hashlib.sha256).hexdigest()


class HttpZelloClient:
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        api_key: str,
        *,
        timeout: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._username = username.strip()
        self._password = password
        self._api_key = api_key
        self._sid: str | None = None
        self._lock = asyncio.Lock()
        self._http = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "veresote-muveletiranyitas/1.0", "Accept": "application/json"},
        )

    # --- alacsony szint ------------------------------------------------------

    async def _raw(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | list[tuple[str, Any]] | None = None,
        data: dict[str, Any] | None = None,
        timeout: float | None = None,
        ok_codes: tuple[str, ...] = ("200",),
    ) -> dict[str, Any]:
        """Egy HTTP hívás; a ``code`` mezőt ellenőrzi. Hitelesítő adatot nem naplóz."""
        api_name = path.split("?")[0]
        try:
            kw: dict[str, Any] = {"timeout": timeout} if timeout else {}
            resp = await self._http.request(method, path, params=params, data=data, **kw)
        except httpx.HTTPError as exc:
            raise ZelloConnectionError(type(exc).__name__, api_name) from exc
        try:
            payload = resp.json()
        except ValueError as exc:
            raise ZelloConnectionError(f"nem JSON válasz (HTTP {resp.status_code})", api_name) from exc
        if not isinstance(payload, dict):
            raise ZelloConnectionError("váratlan válaszformátum", api_name)
        code = str(payload.get("code", ""))
        if code not in ok_codes:
            raise ZelloError(code, str(payload.get("status", "")), api_name)
        return payload

    async def _login(self) -> None:
        """gettoken + auth. Hívó felel a lockért."""
        self._sid = None
        tok = await self._raw("GET", "/user/gettoken")
        token, sid = tok.get("token"), tok.get("sid")
        if not token or not sid:
            raise ZelloConnectionError("a gettoken válaszból hiányzik a token vagy a sid", "/user/gettoken")
        mac = compute_api_mac(self._api_key, self._username, str(token))
        try:
            await self._raw(
                "POST",
                "/user/auth",
                params={"sid": sid},
                data={"username": self._username, "password": self._password, "api_mac": mac},
            )
        except ZelloError as exc:
            if isinstance(exc, ZelloConnectionError):
                raise
            raise ZelloAuthError(exc.code, exc.status, "/user/auth") from exc
        self._sid = str(sid)
        log.info("Zello bejelentkezés sikeres (felhasználó: %s)", self._username)

    async def _ensure_session(self) -> str:
        async with self._lock:
            if self._sid is None:
                await self._login()
            assert self._sid is not None
            return self._sid

    async def _call(self, path: str, params: list[tuple[str, Any]] | None = None, *, method: str = "GET",
                    timeout: float | None = None, ok_codes: tuple[str, ...] = ("200",),
                    data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Hitelesített hívás; lejárt munkamenetnél egyszer újra bejelentkezik."""
        for attempt in (1, 2):
            sid = await self._ensure_session()
            try:
                return await self._raw(method, path, params=[("sid", sid), *(params or [])], timeout=timeout,
                                       ok_codes=ok_codes, data=data)
            except ZelloError as exc:
                if exc.needs_reauth and attempt == 1:
                    log.warning("Zello munkamenet lejárt (%s), újra-bejelentkezés", exc.code)
                    async with self._lock:
                        if self._sid == sid:
                            self._sid = None
                    continue
                raise
        raise AssertionError("unreachable")

    # --- interfész -----------------------------------------------------------

    async def list_users(self) -> list[ZelloUser]:
        users: list[ZelloUser] = []
        for page in range(MAX_PAGES):
            payload = await self._call(f"/user/get/max/{PAGE_SIZE}/start/{page * PAGE_SIZE}")
            batch = parse_users(payload)
            users.extend(batch)
            if len(payload.get("users") or []) < PAGE_SIZE:
                break
        return users

    async def create_user(self, username: str, password: str, *, full_name: str = "", email: str = "",
                          channels: tuple[str, ...] = ()) -> None:
        """Új Zello Work felhasználó (user/save, add=true: létezőt nem ír felül) + csatornákhoz adás.

        A Zello API a jelszót MD5-hash formában várja (ez a protokoll előírása, nem tárolás)."""
        data = {"name": username, "password": hashlib.md5(password.encode(), usedforsecurity=False).hexdigest(),
                "add": "true", "admin": "false"}
        if full_name:
            data["full_name"] = full_name
        if email:
            data["email"] = email
        await self._call("/user/save", method="POST", data=data)
        for ch in channels:
            await self._call(f"/user/addto/{quote(ch, safe='')}", method="POST", data={"login[]": [username]})

    async def list_channels(self) -> list[str]:
        out: list[str] = []
        for page in range(MAX_PAGES):
            payload = await self._call(f"/channel/get/max/{PAGE_SIZE}/start/{page * PAGE_SIZE}")
            out.extend(parse_channels(payload))
            if len(payload.get("channels") or []) < PAGE_SIZE:
                break
        return sorted(set(out), key=str.lower)

    async def get_locations(self) -> list[ZelloLocation]:
        out: list[ZelloLocation] = []
        start = 0
        for _ in range(MAX_PAGES):
            payload = await self._call(
                "/location/get", [("filter", "none"), ("start", start), ("max", PAGE_SIZE)]
            )
            raw = payload.get("locations") or []
            out.extend(parse_locations(payload))
            returned = int(payload.get("returned") or len(raw))
            total = int(payload.get("total") or 0)
            start += returned
            if returned == 0 or returned < PAGE_SIZE or start >= total:
                break
        return out

    async def get_user_history(self, username: str, start_ts: int, end_ts: int) -> list[ZelloLocation]:
        path = f"/location/getuser/{quote(username, safe='')}/history"
        out: list[ZelloLocation] = []
        start = 0
        for _ in range(MAX_PAGES):
            try:
                payload = await self._call(
                    path,
                    [("start_ts", start_ts), ("end_ts", end_ts), ("start", start), ("max", PAGE_SIZE)],
                )
            except ZelloConnectionError:
                raise
            except ZelloError as exc:
                if exc.code in ("302", "303", "404"):
                    raise  # jogosultsági hiba / nem létező felhasználó – nem a history hiánya
                raise ZelloHistoryUnavailable(exc.code, exc.status, path) from exc
            if "locations" not in payload and "features" not in payload:
                # Ha a history nincs engedélyezve, a szerver jellemzően csak az aktuális pozíciót adja.
                raise ZelloHistoryUnavailable("200", "no-history", path)
            raw_count = len(payload.get("locations") or payload.get("features") or [])
            out.extend(parse_history(payload, username))
            returned = int(payload.get("returned") or raw_count)
            total = int(payload.get("total") or 0)
            start += returned
            if returned == 0 or returned < PAGE_SIZE or start >= total:
                break
        return out

    async def get_message_history(self, start_ts: int, end_ts: int) -> list[ZelloHistoryMessage]:
        """Rádióforgalom metaadatai (history/getmetadata), időrendben, lapozva."""
        out: list[ZelloHistoryMessage] = []
        start = 0
        for _ in range(MAX_PAGES):
            payload = await self._call(
                "/history/getmetadata",
                [("start_ts", start_ts), ("end_ts", end_ts), ("max", PAGE_SIZE), ("start", start),
                 ("sort", "ts"), ("sort_order", "asc")],
                method="POST",
            )
            raw = payload.get("messages") or []
            out.extend(parse_history_messages(payload))
            returned = int(payload.get("returned") or len(raw))
            start += returned
            if returned == 0 or start >= int(payload.get("total") or 0):
                break
        return out

    async def get_media(self, media_key: str, *, max_wait_s: float = 90.0) -> tuple[bytes, str]:
        """Hanganyag letöltése (history/getmedia, long-poll). Visszaad: (bájtok, kiterjesztés)."""
        path = f"/history/getmedia/key/{quote(media_key, safe='')}"
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max_wait_s
        while True:
            try:
                # a dokumentáció szerint a 201/202 kód is érvényes (sorban áll / konvertálás folyik)
                payload = await self._call(path, timeout=40.0, ok_codes=("200", "201", "202"))
            except ZelloConnectionError as exc:
                if "Timeout" in str(exc) and loop.time() < deadline:
                    continue  # a dokumentáció szerint időtúllépéskor ismételni kell
                raise
            if payload.get("url"):
                break
            if loop.time() >= deadline:
                raise ZelloConnectionError("a hanganyag konvertálása nem készült el időben", path)
            await asyncio.sleep(2)
        url = str(payload["url"])
        if not url.startswith("https://"):
            raise ZelloConnectionError("nem biztonságos média-URL", path)
        # A Zello a hangot a hálózat saját címén adja ki, és csak bejelentkezett munkamenettel
        # (sid) engedi letölteni – sid nélkül 403 "Not authorized". A sid-et KIZÁRÓLAG a hálózat
        # saját hosztjának küldjük el; bármely más cím (pl. CDN) azonosító nélkül kapja a kérést.
        own_host = (urlsplit(url).hostname or "").lower() == (urlsplit(self._base_url).hostname or "").lower()
        try:
            if own_host:
                sid = await self._ensure_session()
                resp = await self._http.get(url, params={"sid": sid}, timeout=60.0)
                if resp.status_code in (401, 403):  # lejárt munkamenet: egyszer újra bejelentkezünk
                    async with self._lock:
                        if self._sid == sid:
                            self._sid = None
                    sid = await self._ensure_session()
                    resp = await self._http.get(url, params={"sid": sid}, timeout=60.0)
                resp.raise_for_status()
            else:
                async with httpx.AsyncClient(timeout=60, follow_redirects=True) as dl:
                    resp = await dl.get(url)
                    resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ZelloConnectionError(f"letöltési hiba (HTTP {exc.response.status_code})", "history/getmedia") from exc
        except httpx.HTTPError as exc:
            raise ZelloConnectionError(f"letöltési hiba ({type(exc).__name__})", "history/getmedia") from exc
        ext = url.rsplit("?", 1)[0].rsplit(".", 1)[-1].lower()
        return resp.content, ext if ext in ("mp3", "ogg", "opus", "wav", "m4a") else "mp3"

    async def close(self) -> None:
        if self._sid:
            try:
                await self._raw("GET", "/user/logout", params={"sid": self._sid})
                log.info("Zello kijelentkezés megtörtént")
            except Exception as exc:  # noqa: BLE001 – leálláskor nem dobhatunk
                log.warning("Zello kijelentkezés sikertelen: %s", type(exc).__name__)
            self._sid = None
        await self._http.aclose()
