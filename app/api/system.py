"""Állapot, Zello felhasználólista, mock demó-szektorok."""

from __future__ import annotations

import logging
import re
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth import current_user, generate_temp_password, require_admin
from app.config import Settings, app_settings
from app.models import AppUser
from app.version import version_info
from app.services.pois import poi_catalog
from app.services.roles import role_catalog
from app.zello.errors import ZelloError

router = APIRouter(prefix="/api", tags=["system"], dependencies=[Depends(current_user)])
log = logging.getLogger(__name__)


@router.get("/status")
def status_(request: Request, settings: Settings = Depends(app_settings)) -> dict[str, Any]:
    return {
        "server_time": int(time.time()),
        "version": version_info(),
        "mock_mode": settings.mock_mode,
        "poller": request.app.state.poller.state.as_dict(),
        "config": {
            "poll_interval_seconds": settings.poll_interval_seconds,
            "accuracy_threshold_m": settings.accuracy_threshold_m,
            "accuracy_mode": settings.accuracy_mode,
            "stale_minutes": settings.stale_minutes,
            "alert_no_report_minutes": settings.alert_no_report_minutes,
            "low_battery_percent": settings.low_battery_percent,
            "coverage_buffer_m": settings.coverage_buffer_m,
            "retention_days": settings.retention_days,
            "map_center": [settings.mock_center_lat, settings.mock_center_lon],
            "basemaps": settings.resolved_basemaps(),
        },
        "roles": role_catalog(),
        "poi_kinds": poi_catalog(),
        "dispatch": {"enabled": getattr(request.app.state, "dispatcher", None) is not None,
                     "default_channel": settings.zello_dispatch_channel,
                     "arrival_radius_m": settings.arrival_radius_m},
    }


@router.get("/zello/users")
async def zello_users(request: Request, settings: Settings = Depends(app_settings)) -> list[dict[str, Any]]:
    """A Zello hálózat felhasználói (résztvevők kiválasztásához), az aktuális pozíció meglétével.

    A technikai fiókok (admin, echo, az app API-fiókja – ZELLO_HIDDEN_USERS) nem jelennek meg."""
    client = request.app.state.zello
    hidden = settings.hidden_zello_users()
    try:
        users = await client.list_users()
        try:
            located = {loc.username: loc for loc in await client.get_locations()}
        except ZelloError:
            located = {}
    except ZelloError as exc:
        raise HTTPException(502, str(exc)) from exc
    now = int(time.time())
    out = []
    for u in users:
        if u.username.lower() in hidden:
            continue
        loc = located.get(u.username)
        out.append(
            {
                "username": u.username,
                "full_name": u.full_name,
                "channels": list(u.channels),
                "last_report_age_s": (now - loc.last_report) if loc else None,
            }
        )
    out.sort(key=lambda x: x["full_name"].lower())
    return out


class ZelloUserIn(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    full_name: str = Field(default="", max_length=100)
    email: str = Field(default="", max_length=200)
    channels: list[str] = Field(default_factory=list, max_length=20)


ZELLO_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
ZELLO_CREATE_ERRORS = {
    "405": (409, "Ilyen Zello-felhasználó már van."),
    "407": (409, "Elfogyott a Zello-csomag felhasználói kerete – a Zellótól kérhető több hely."),
    "302": (502, "Az app Zello-fiókjának nincs admin (webkonzol) joga, ezért nem hozhat létre felhasználót."),
    "404": (400, "A kiválasztott csatorna nem létezik a Zello-hálózaton."),
}


@router.post("/zello/users", status_code=201, dependencies=[Depends(require_admin)])
async def create_zello_user(body: ZelloUserIn, request: Request, settings: Settings = Depends(app_settings),
                            user: AppUser = Depends(current_user)) -> dict[str, Any]:
    """Új Zello Work fiók egy keresőnek (#6), ideiglenes jelszóval – csak adminnak. A jelszó csak egyszer látszik."""
    client = request.app.state.zello
    if not hasattr(client, "create_user"):
        raise HTTPException(501, "Ez a Zello-kapcsolat nem tud felhasználót létrehozni")
    name = body.username.strip().lower()
    if not ZELLO_USERNAME_RE.match(name) or name in settings.hidden_zello_users():
        raise HTTPException(400, "A Zello-felhasználónév kisbetű, szám, pont, kötőjel vagy aláhúzás lehet "
                                 "(pl. kovacs.janos); e-mail-cím nem lehet.")
    if body.email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", body.email.strip()):
        raise HTTPException(400, "Érvénytelen e-mail-cím")
    password = generate_temp_password()
    try:
        await client.create_user(name, password, full_name=body.full_name.strip(), email=body.email.strip(),
                                 channels=tuple(c for c in body.channels if c))
    except ZelloError as exc:
        status, msg = ZELLO_CREATE_ERRORS.get(exc.code, (502, str(exc)))
        raise HTTPException(status, msg) from exc
    log.info("Zello-felhasználó létrehozva: %s (csatornák: %s) – %s", name, ", ".join(body.channels) or "–",
             user.username)
    return {"username": name, "password": password, "network": settings.zello_network,
            "channels": body.channels}


@router.get("/mock/sectors")
def mock_sectors(request: Request, settings: Settings = Depends(app_settings)) -> dict[str, Any]:
    if not settings.mock_mode:
        raise HTTPException(404, "Csak MOCK_MODE-ban érhető el")
    return {"type": "FeatureCollection", "features": request.app.state.zello.demo_sectors()}
