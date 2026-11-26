"""Kijelölt offline-irányítógépek kezelése (csak adminnak)."""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_admin
from app.db import get_db
from app.models import AppUser, TrustedDevice

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/devices", tags=["devices"], dependencies=[Depends(require_admin)])


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def trusted_device(request: Request, db: Session) -> TrustedDevice | None:
    """Érvényes eszköz-cookie feloldása; legfeljebb ötpercenként frissíti az utolsó észlelést."""
    token = request.cookies.get("zsar_device")
    if not token:
        return None
    device = db.scalar(select(TrustedDevice).where(TrustedDevice.token_hash == _token_hash(token)))
    if device is None or device.revoked:
        return None
    now = int(time.time())
    if device.last_seen_at is None or now - device.last_seen_at >= 300:
        device.last_seen_at = now
        db.commit()
    return device


def _dict(device: TrustedDevice, request: Request, *, this_device: bool | None = None) -> dict[str, Any]:
    token = request.cookies.get("zsar_device")
    return {
        "id": device.id,
        "name": device.name,
        "created_by": device.created_by,
        "created_at": device.created_at,
        "last_seen_at": device.last_seen_at,
        "revoked": bool(device.revoked),
        "this_device": (bool(token and _token_hash(token) == device.token_hash)
                        if this_device is None else this_device),
    }


@router.get("")
def list_devices(request: Request, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    devices = db.scalars(select(TrustedDevice).order_by(TrustedDevice.name)).all()
    return [_dict(device, request) for device in devices]


class DeviceIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)


@router.post("", status_code=201)
def create_device(body: DeviceIn, request: Request, response: Response, db: Session = Depends(get_db),
                  admin: AppUser = Depends(require_admin)) -> dict[str, Any]:
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "A gép neve nem lehet üres")
    old_device = trusted_device(request, db)
    if old_device is not None:
        old_device.revoked = True
        db.commit()

    token = secrets.token_urlsafe(32)
    device = TrustedDevice(name=name, token_hash=_token_hash(token), created_by=admin.username)
    db.add(device)
    db.commit()
    response.set_cookie(
        "zsar_device",
        token,
        httponly=True,
        samesite="strict",
        secure=request.app.state.settings.cookie_secure,
        max_age=365 * 24 * 60 * 60,
        path="/",
    )
    log.info("Kijelölt offline-gép: %s (%s)", name, admin.username)
    return _dict(device, request, this_device=True)


@router.delete("/{device_id}")
def revoke_device(device_id: int, request: Request, response: Response,
                  db: Session = Depends(get_db)) -> dict[str, bool]:
    device = db.get(TrustedDevice, device_id)
    if device is None:
        raise HTTPException(404, "Nincs ilyen kijelölt gép")
    token = request.cookies.get("zsar_device")
    this_device = bool(token and _token_hash(token) == device.token_hash)
    device.revoked = True
    db.commit()
    if this_device:
        response.delete_cookie("zsar_device", path="/")
    return {"revoked": True}
