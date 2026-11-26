"""Drón élőkép: a MediaMTX fogadja a DJI Fly RTMP-adását, a böngésző HLS-en, a mi szerverünkön át nézi.

Pilótánként állandó csatorna (``DroneStream``): saját útvonal + kulcs, így a pilóta a DJI Fly-ban egyszer
állítja be. A belépés nélküli pilóta-oldal (``/pilot/<token>``) mutatja neki a saját RTMP-címét.

* ``/internal/mediamtx-auth`` – a MediaMTX HTTP-hitelesítése (csak a belső Docker-hálózatról).
  Adás (publish) csak a ``drone`` útvonalra és csak a ``DRONE_STREAM_KEY`` jelszóval;
  olvasás csak HLS-en (a HLS-port nincs kinyitva, így azt csak az app éri el).
* ``/api/drone/status`` – él-e az adás.
* ``/api/drone/hls/...`` – bejelentkezéshez kötött HLS-proxy (így a Cloudflare tunnelen / Caddyn át is működik).
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import re
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

import secrets

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import current_user, require_admin
from app.config import Settings, app_settings
from app.db import get_db
from app.models import AppSetting, AppUser, DroneStream

log = logging.getLogger(__name__)

internal = APIRouter(include_in_schema=False)
router = APIRouter(prefix="/api/drone", tags=["drone"], dependencies=[Depends(current_user)])

STREAM_PATH = "drone"
SAFE_PATH = re.compile(r"^[A-Za-z0-9_\-]+(\.[A-Za-z0-9]+)?$|^[A-Za-z0-9_\-]+/[A-Za-z0-9_\-.]+$")
PROXY_HEADERS = ("x-forwarded-for", "cf-connecting-ip", "x-real-ip", "forwarded")


def _enabled(settings: Settings) -> bool:
    return settings.drone_live_enabled or bool(settings.drone_stream_key.get_secret_value())


STREAM_PATH_RE = re.compile(r"^d-[a-z0-9]{6,16}$")
RTMP_BASE_KEY = "drone_rtmp_base"


def _known_path(db: Session, path: str, settings: Settings) -> DroneStream | None | bool:
    """A DroneStream, ha ilyen útvonal van; True a régi „drone” útvonalra (ha van régi kulcs); különben None."""
    if path == STREAM_PATH and settings.drone_stream_key.get_secret_value():
        return True
    if not STREAM_PATH_RE.match(path):
        return None
    return db.scalar(select(DroneStream).where(DroneStream.path == path))


def _is_internal(request: Request) -> bool:
    """A kérés közvetlenül a belső hálózatról jön (nem proxyn / tunnelen át)."""
    if any(h in request.headers for h in PROXY_HEADERS):
        return False
    host = request.client.host if request.client else ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


@internal.post("/internal/mediamtx-auth")
async def mediamtx_auth(request: Request, settings: Settings = Depends(app_settings),
                        db: Session = Depends(get_db)) -> Response:
    if not _enabled(settings) or not _is_internal(request):
        return Response(status_code=403)
    try:
        body: dict[str, Any] = await request.json()
    except ValueError:
        return Response(status_code=400)
    action, path, proto = body.get("action"), str(body.get("path") or ""), body.get("protocol")
    known = _known_path(db, path, settings)
    if action == "publish":
        expected = (settings.drone_stream_key.get_secret_value() if known is True
                    else known.stream_key if isinstance(known, DroneStream) else "")
        ok = bool(expected) and hmac.compare_digest(str(body.get("password") or ""), expected)
        if ok:
            log.info("Drón élőkép: adás indult (forrás IP: %s)", body.get("ip"))
        else:
            log.warning("Drón élőkép: elutasított adás (útvonal: %r, IP: %s)", path[:40], body.get("ip"))
        return Response(status_code=200 if ok else 401)
    if action == "read" and proto == "hls" and known:
        return Response(status_code=200)
    if action == "api":
        return Response(status_code=200)
    return Response(status_code=403)


def _client(request: Request) -> httpx.AsyncClient:
    c = getattr(request.app.state, "drone_http", None)
    if c is None:
        c = httpx.AsyncClient(timeout=httpx.Timeout(10.0, read=20.0))
        request.app.state.drone_http = c
    return c


@router.get("/status")
async def status(request: Request, settings: Settings = Depends(app_settings)) -> dict[str, Any]:
    if not _enabled(settings):
        return {"enabled": False, "live": False}
    out: dict[str, Any] = {"enabled": True, "live": False, "rtmp_hint": settings.drone_rtmp_hint or None,
                           "path": STREAM_PATH}
    try:
        r = await _client(request).get(f"{settings.mediamtx_api_url}/v3/paths/get/{STREAM_PATH}")
        if r.status_code == 200:
            d = r.json()
            out.update(live=bool(d.get("ready")), since=d.get("readyTime"), tracks=d.get("tracks") or [],
                       readers=len(d.get("readers") or []))
        elif r.status_code != 404:
            out["error"] = f"MediaMTX válasz: {r.status_code}"
    except httpx.HTTPError:
        out["error"] = "A médiaszerver (MediaMTX) nem érhető el"
    return out


@router.get("/hls/{path:path}")
async def hls_proxy(path: str, request: Request, settings: Settings = Depends(app_settings)) -> Response:
    if not _enabled(settings):
        raise HTTPException(404, "A drón élőkép nincs bekapcsolva")
    if ".." in path or not SAFE_PATH.match(path):
        raise HTTPException(400, "Érvénytelen útvonal")
    return await _proxy_hls(request, settings, STREAM_PATH, path)


async def _proxy_hls(request: Request, settings: Settings, stream_path: str, path: str) -> Response:
    url = f"{settings.mediamtx_hls_url}/{stream_path}/{path}"
    client = _client(request)
    try:
        upstream = await client.send(client.build_request("GET", url, params=dict(request.query_params)),
                                     stream=True)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "A médiaszerver nem érhető el") from exc
    if upstream.status_code != 200:
        await upstream.aclose()
        raise HTTPException(404 if upstream.status_code == 404 else 502, "Nincs élő drónkép")
    headers = {"Cache-Control": "no-store", "Content-Type": upstream.headers.get("content-type",
                                                                                   "application/octet-stream")}

    async def body():  # type: ignore[no-untyped-def]
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(body(), headers=headers)



# --- pilótánkénti csatornák ---------------------------------------------------------


def _rtmp_base(db: Session, settings: Settings) -> str:
    row = db.get(AppSetting, RTMP_BASE_KEY)
    return (row.value if row and row.value else settings.drone_rtmp_hint or "").rstrip("/")


def rtmp_url(base: str, ds: DroneStream) -> str:
    """A DJI Fly „Egyéni RTMP” mezőjébe írandó teljes cím (állandó, amíg a kulcs vagy a szervercím nem változik)."""
    return f"{base or 'rtmp://<szerver-címe>:1935'}/{ds.path}?user=drone&pass={ds.stream_key}"


async def _live_paths(request: Request, settings: Settings) -> tuple[dict[str, dict], str | None]:
    try:
        r = await _client(request).get(f"{settings.mediamtx_api_url}/v3/paths/list")
        if r.status_code != 200:
            return {}, f"MediaMTX válasz: {r.status_code}"
        return {i.get("name"): i for i in r.json().get("items") or [] if i.get("ready")}, None
    except (httpx.HTTPError, ValueError):
        return {}, "A médiaszerver (MediaMTX) nem érhető el"


def _stream_dict(ds: DroneStream, base: str, live: dict[str, dict], *, secrets_too: bool) -> dict[str, Any]:
    d: dict[str, Any] = {"id": ds.id, "name": ds.name, "zello_username": ds.zello_username, "path": ds.path,
                         "live": ds.path in live, "since": (live.get(ds.path) or {}).get("readyTime")}
    if secrets_too:
        d.update(rtmp_url=rtmp_url(base, ds), pilot_path=f"/pilot/{ds.pilot_token}")
    return d


def _require_enabled(settings: Settings) -> None:
    if not _enabled(settings):
        raise HTTPException(404, "A drón élőkép nincs bekapcsolva (DRONE_LIVE_ENABLED=true)")


@router.get("/streams")
async def list_streams(request: Request, settings: Settings = Depends(app_settings),
                       db: Session = Depends(get_db)) -> dict[str, Any]:
    """Csatornák élő állapottal. A titkos RTMP-címet és pilóta-linket is visszaadja (bejelentkezett irányítónak)."""
    if not _enabled(settings):
        return {"enabled": False, "streams": []}
    live, err = await _live_paths(request, settings)
    base = _rtmp_base(db, settings)
    streams = [_stream_dict(ds, base, live, secrets_too=True)
               for ds in db.scalars(select(DroneStream).order_by(DroneStream.name))]
    if settings.drone_stream_key.get_secret_value():  # régi, egyetlen kulcsos csatorna
        streams.append({"id": None, "name": "Drón (régi beállítás)", "zello_username": None, "path": STREAM_PATH,
                        "live": STREAM_PATH in live, "since": (live.get(STREAM_PATH) or {}).get("readyTime")})
    return {"enabled": True, "rtmp_base": base, "error": err, "streams": streams}


class StreamIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    zello_username: str | None = Field(default=None, max_length=100)


def _new_secrets(ds: DroneStream) -> None:
    ds.stream_key = secrets.token_urlsafe(18)
    ds.pilot_token = secrets.token_urlsafe(24)


@router.post("/streams", status_code=201)
def create_stream(body: StreamIn, settings: Settings = Depends(app_settings), db: Session = Depends(get_db),
                  user: AppUser = Depends(current_user)) -> dict[str, Any]:
    _require_enabled(settings)
    ds = DroneStream(name=body.name.strip(), zello_username=(body.zello_username or "").strip() or None,
                     path="d-" + "".join(secrets.choice("abcdefghijkmnpqrstuvwxyz23456789") for _ in range(8)),
                     created_by=user.username)
    _new_secrets(ds)
    db.add(ds)
    db.commit()
    log.info("Drón élőkép-csatorna létrehozva: %s (%s) – %s", ds.name, ds.path, user.username)
    return _stream_dict(ds, _rtmp_base(db, settings), {}, secrets_too=True)


def _get_stream(db: Session, sid: int) -> DroneStream:
    ds = db.get(DroneStream, sid)
    if ds is None:
        raise HTTPException(404, "Nincs ilyen csatorna")
    return ds


@router.patch("/streams/{sid}")
def patch_stream(sid: int, body: StreamIn, settings: Settings = Depends(app_settings),
                 db: Session = Depends(get_db)) -> dict[str, Any]:
    ds = _get_stream(db, sid)
    ds.name = body.name.strip()
    ds.zello_username = (body.zello_username or "").strip() or None
    db.commit()
    return _stream_dict(ds, _rtmp_base(db, settings), {}, secrets_too=True)


@router.post("/streams/{sid}/new-key")
def new_key(sid: int, settings: Settings = Depends(app_settings), db: Session = Depends(get_db),
            user: AppUser = Depends(current_user)) -> dict[str, Any]:
    """Új kulcs és pilóta-link (ha a régi kiszivárgott). A DJI Fly-ban újra be kell állítani."""
    ds = _get_stream(db, sid)
    _new_secrets(ds)
    db.commit()
    log.info("Drón élőkép: új kulcs – %s (%s) – %s", ds.name, ds.path, user.username)
    return _stream_dict(ds, _rtmp_base(db, settings), {}, secrets_too=True)


@router.delete("/streams/{sid}", dependencies=[Depends(require_admin)])
def delete_stream(sid: int, db: Session = Depends(get_db)) -> dict:
    db.delete(_get_stream(db, sid))
    db.commit()
    return {"deleted": True}


class ConfigIn(BaseModel):
    rtmp_base: str = Field(max_length=200)


@router.put("/config", dependencies=[Depends(require_admin)])
def set_config(body: ConfigIn, db: Session = Depends(get_db)) -> dict[str, str]:
    """A szerver RTMP-címe a pilóták felé (pl. rtmp://192.168.1.20:1935 vagy rtmp://ic.example.org:1935)."""
    base = body.rtmp_base.strip().rstrip("/")
    if base and not re.fullmatch(r"rtmps?://[A-Za-z0-9.\-]+(:\d{1,5})?", base):
        raise HTTPException(400, "Formátum: rtmp://<IP-cím vagy domain>:1935")
    row = db.get(AppSetting, RTMP_BASE_KEY) or AppSetting(key=RTMP_BASE_KEY)
    row.value = base
    db.add(row)
    db.commit()
    return {"rtmp_base": base}


@router.get("/live/{stream_path}/{path:path}")
async def live_hls(stream_path: str, path: str, request: Request, settings: Settings = Depends(app_settings),
                   db: Session = Depends(get_db)) -> Response:
    _require_enabled(settings)
    if not _known_path(db, stream_path, settings):
        raise HTTPException(404, "Nincs ilyen csatorna")
    if ".." in path or not SAFE_PATH.match(path):
        raise HTTPException(400, "Érvénytelen útvonal")
    return await _proxy_hls(request, settings, stream_path, path)


# --- pilóta-oldal (belépés nélkül, a titkos token alapján) ---------------------------

pilot = APIRouter(include_in_schema=False)


@pilot.get("/api/pilot/{token}")
async def pilot_info(token: str, request: Request, settings: Settings = Depends(app_settings),
                     db: Session = Depends(get_db)) -> dict[str, Any]:
    ds = db.scalar(select(DroneStream).where(DroneStream.pilot_token == token)) if len(token) >= 20 else None
    if ds is None or not _enabled(settings):
        raise HTTPException(404, "Érvénytelen vagy lejárt pilóta-link")
    live, _ = await _live_paths(request, settings)
    base = _rtmp_base(db, settings)
    return {"name": ds.name, "rtmp_url": rtmp_url(base, ds), "server_set": bool(base),
            "server": base, "stream_name": f"{ds.path}?user=drone&pass={ds.stream_key}", "live": ds.path in live}
