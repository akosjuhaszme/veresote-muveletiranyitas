"""Bejelentkezés / kijelentkezés."""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import (check_password_strength, current_user, hash_password, password_fingerprint, throttle,
                      user_throttle, verify_password)
from app.db import get_db
from app.api.devices import trusted_device
from app.config import Settings, app_settings
from app.models import AppUser
from app.services.changelog import changelog_sections, parse_version, whats_new as select_whats_new
from app.version import APP_VERSION

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/auth", tags=["auth"])
_DUMMY_HASH = hash_password("dummy-password-for-timing")


class LoginIn(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=200)


def _client_key(request: Request) -> str:
    # A kliens IP-t a uvicorn --proxy-headers állítja be a megbízható proxy (Caddy) fejléce alapján;
    # a nyers X-Forwarded-For-t nem olvassuk, mert az hamisítható. Cloudflare Tunnel mögött (és csak ott)
    # a CF-Connecting-IP megbízható: a Cloudflare mindig felülírja.
    if request.app.state.settings.trust_cf_connecting_ip:
        cf = request.headers.get("cf-connecting-ip", "").strip()
        if cf:
            return cf
    return request.client.host if request.client else "?"


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> dict:
    key = _client_key(request)
    ukey = "user:" + body.username.strip().lower()[:64]
    if throttle.blocked(key) or user_throttle.blocked(ukey):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Túl sok sikertelen próbálkozás, próbáld később.")
    user = db.scalar(select(AppUser).where(AppUser.username == body.username.strip()))
    # nem létező felhasználónál is fusson bcrypt, hogy az időzítés ne árulja el a létezést
    ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not ok or user.disabled:
        throttle.fail(key)
        user_throttle.fail(ukey)
        log.warning("Sikertelen bejelentkezés (felhasználó: %r)", body.username[:64])  # %r: ne lehessen naplósort hamisítani
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Hibás felhasználónév vagy jelszó")
    throttle.reset(key)
    user_throttle.reset(ukey)
    request.session.clear()
    request.session["uid"] = user.id
    request.session["pv"] = password_fingerprint(user)
    user.last_login_at = int(time.time())
    db.commit()
    log.info("Bejelentkezett: %s", user.username)
    return _me(user)


@router.post("/logout")
def logout(request: Request) -> dict:
    request.session.clear()
    return {"ok": True}


def _me(user: AppUser) -> dict:
    return {"username": user.username, "is_admin": user.is_admin,
            "must_change_password": bool(user.must_change_password)}


@router.get("/me")
def me(request: Request, db: Session = Depends(get_db), user: AppUser = Depends(current_user)) -> dict:
    device = trusted_device(request, db)
    return {**_me(user), "offline_device": device.name if device is not None else None}


@router.get("/whats-new")
def whats_new(
    include_all: bool = Query(default=False, alias="all"),
    settings: Settings = Depends(app_settings),
    user: AppUser = Depends(current_user),
) -> dict:
    """A felhasználó által még nem látott kiadások changelog-szakaszai; ?all=1: a legutóbbiak, ha már látta is."""
    sections = changelog_sections(settings.changelog_path)
    unseen = select_whats_new(user.last_seen_version, APP_VERSION, sections)
    if include_all:
        # a legutóbbi (legfeljebb 5) kiadás, ami nem újabb a futó verziónál
        selected = select_whats_new("0000.00.00", APP_VERSION, sections)
    else:
        selected = unseen
    show = not user.must_change_password and bool(unseen)
    return {"version": APP_VERSION, "show": show, "sections": selected}


class SeenIn(BaseModel):
    version: str | None = Field(default=None, max_length=40)


@router.post("/whats-new/seen")
def whats_new_seen(body: SeenIn | None = None, db: Session = Depends(get_db),
                   user: AppUser = Depends(current_user)) -> dict:
    """A megjelenített verzió „látott” lesz. Visszafelé nem léptetünk (visszaállítás után se jöjjön újra)."""
    current = parse_version(APP_VERSION)
    shown = parse_version(body.version) if body and body.version else None
    target = body.version if shown is not None and current is not None and shown <= current else APP_VERSION
    stored = parse_version(user.last_seen_version) if user.last_seen_version else None
    if parse_version(target) is not None and (stored is None or parse_version(target) > stored):
        user.last_seen_version = target
        db.commit()
    return {"ok": True}


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@router.post("/password")
def change_password(body: PasswordChangeIn, request: Request, db: Session = Depends(get_db),
                    user: AppUser = Depends(current_user)) -> dict:
    """Saját jelszó cseréje (az ideiglenes jelszóé is). A többi eszközön a munkamenet megszűnik."""
    ukey = "user:" + user.username.lower()
    if user_throttle.blocked(ukey):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Túl sok sikertelen próbálkozás, próbáld később.")
    if not verify_password(body.current_password, user.password_hash):
        user_throttle.fail(ukey)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A jelenlegi jelszó nem megfelelő")
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Az új jelszó nem egyezhet a régivel")
    try:
        check_password_strength(body.new_password, user.username)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    db.commit()
    request.session["pv"] = password_fingerprint(user)  # ez a munkamenet marad, a többi kijelentkezik
    log.info("Jelszó módosítva: %s", user.username)
    return _me(user)
