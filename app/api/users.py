"""Felhasználókezelés (csak adminnak): új irányító, ideiglenes jelszó, admin jog, letiltás, törlés."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth import USERNAME_RE, generate_temp_password, hash_password, require_admin
from app.db import get_db
from app.models import AppUser, Feedback

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/users", tags=["users"], dependencies=[Depends(require_admin)])


def _dict(u: AppUser) -> dict[str, Any]:
    return {"id": u.id, "username": u.username, "is_admin": u.is_admin, "disabled": bool(u.disabled),
            "must_change_password": bool(u.must_change_password), "created_at": u.created_at,
            "last_login_at": u.last_login_at}


def _get(db: Session, uid: int) -> AppUser:
    u = db.get(AppUser, uid)
    if u is None:
        raise HTTPException(404, "Nincs ilyen felhasználó")
    return u


def _active_admins(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(AppUser).where(
        AppUser.is_admin.is_(True), AppUser.disabled.is_(False))) or 0


def _guard_last_admin(db: Session, u: AppUser) -> None:
    if u.is_admin and not u.disabled and _active_admins(db) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ő az utolsó aktív admin – előbb adj adminjogot valaki másnak.")


@router.get("")
def list_users(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [_dict(u) for u in db.scalars(select(AppUser).order_by(AppUser.username))]


class UserIn(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    is_admin: bool = False


@router.post("", status_code=201)
def create(body: UserIn, db: Session = Depends(get_db), admin: AppUser = Depends(require_admin)) -> dict:
    name = body.username.strip()
    if not USERNAME_RE.match(name):
        raise HTTPException(400, "A felhasználónév betű, szám, pont, kötőjel vagy aláhúzás lehet (pl. kovacs.janos)")
    if db.scalar(select(AppUser).where(func.lower(AppUser.username) == name.lower())):
        raise HTTPException(409, "Ilyen felhasználó már van")
    pw = generate_temp_password()
    u = AppUser(username=name, password_hash=hash_password(pw), is_admin=body.is_admin, must_change_password=True)
    db.add(u)
    db.commit()
    log.info("Felhasználó létrehozva: %s%s – %s", name, " (admin)" if body.is_admin else "", admin.username)
    return {"user": _dict(u), "temp_password": pw}


@router.post("/{uid}/reset-password")
def reset_password(uid: int, db: Session = Depends(get_db), admin: AppUser = Depends(require_admin)) -> dict:
    """Elfelejtett jelszó: ideiglenes jelszó (egyszer látható), belépéskor kötelező lecserélni.
    A felhasználó minden munkamenete megszűnik."""
    u = _get(db, uid)
    if u.id == admin.id:
        raise HTTPException(400, "A saját jelszavadat a Jelszócsere menüben módosítsd")
    pw = generate_temp_password()
    u.password_hash = hash_password(pw)
    u.must_change_password = True
    db.commit()
    log.info("Ideiglenes jelszó kiadva: %s – %s", u.username, admin.username)
    return {"user": _dict(u), "temp_password": pw}


class UserPatch(BaseModel):
    is_admin: bool | None = None
    disabled: bool | None = None


@router.patch("/{uid}")
def patch(uid: int, body: UserPatch, db: Session = Depends(get_db), admin: AppUser = Depends(require_admin)) -> dict:
    u = _get(db, uid)
    if u.id == admin.id and (body.is_admin is False or body.disabled):
        raise HTTPException(400, "A saját adminjogodat / fiókodat nem veheted el – kérj meg egy másik admint")
    if (body.is_admin is False and u.is_admin) or (body.disabled and not u.disabled):
        _guard_last_admin(db, u)
    if body.is_admin is not None:
        u.is_admin = body.is_admin
    if body.disabled is not None:
        u.disabled = body.disabled
    db.commit()
    log.info("Felhasználó módosítva: %s (admin=%s, letiltva=%s) – %s", u.username, u.is_admin, u.disabled,
             admin.username)
    return _dict(u)


@router.delete("/{uid}")
def delete(uid: int, db: Session = Depends(get_db), admin: AppUser = Depends(require_admin)) -> dict:
    u = _get(db, uid)
    if u.id == admin.id:
        raise HTTPException(400, "Saját magadat nem törölheted")
    _guard_last_admin(db, u)
    db.execute(update(Feedback).where(Feedback.author == u.username).values(author=f"törölt felhasználó #{u.id}"))
    db.delete(u)
    db.commit()
    log.info("Felhasználó törölve: %s – %s", u.username, admin.username)
    return {"deleted": True}
