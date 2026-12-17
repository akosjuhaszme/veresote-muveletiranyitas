"""Bevetések, résztvevők, csapatok, szektorok, élő adatok, lefedettség, export."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import shapely
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import current_user, require_admin
from app.config import Settings, app_settings
from app.db import get_db
from app.models import (AppUser, Assignment, LocationPoint, Mission, Participant, Poi, PoiPhoto, Sector, Team,
                        now_ts)
from app.services.images import image_response, read_upload
from app.services import mission_data as md
from app.services.alerts import SearcherSnapshot, evaluate_alerts
from app.services.coverage import compute_coverage, parse_geometry
from app.services.export import ExportData, ExportPoi, ExportSector, ExportTrack, to_geojson, to_gpx, to_kml
from app.services.poller import backfill_history, get_active_mission, overlapping_participants
from app.services.assignments import build_text, check_arrivals, distance_m, log_arrival, maps_link, nav_links
from app.services.pois import POI_KINDS
from app.zello.dispatch import DispatchMessage
from app.services.retention import delete_mission
from app.services.events import log_event
from app.services.radiolog import delete_mission_audio
from app.services.usage import track
from app.services.roles import CallsignInput, compute_callsigns, label_with_callsign, roles_from_str, roles_to_str
from app.services.ingest import ingest_locations
from app.services.sector_import import SectorImportError, parse_sector_file
from app.services.track_import import MAX_FILE_BYTES, TrackImportError, parse_track_file, to_locations

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["missions"], dependencies=[Depends(current_user)])

PALETTE = [
    "#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#42d4f4",
    "#f032e6", "#9a6324", "#469990", "#800000", "#808000", "#000075",
    "#bfef45", "#fabed4", "#dcbeff", "#ffd8b1", "#aaffc3", "#a9a9a9",
]
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


# --- sémák -------------------------------------------------------------------


class ParticipantIn(BaseModel):
    zello_username: str = Field(min_length=1, max_length=100)
    display_name: str | None = Field(default=None, max_length=200)
    color: str | None = None
    team_id: int | None = None
    roles: list[str] = []


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    color: str | None = None


class MissionIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    notes: str | None = None
    participants: list[ParticipantIn] = []
    teams: list[TeamIn] = []


class MissionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = None
    dispatch_channel: str | None = Field(default=None, max_length=200)


class ParticipantPatch(BaseModel):
    display_name: str | None = None
    color: str | None = None
    team_id: int | None = None
    clear_team: bool = False
    roles: list[str] | None = None
    # None = nem változik; "" = kézi hívójel törlése (vissza az automatikusra)
    callsign: str | None = Field(default=None, max_length=60)


class TeamPatch(BaseModel):
    name: str | None = None
    color: str | None = None


class SectorIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    geometry: dict[str, Any]
    team_id: int | None = None
    color: str | None = None

    @field_validator("geometry")
    @classmethod
    def _poly(cls, v: dict[str, Any]) -> dict[str, Any]:
        if v.get("type") == "Feature":
            v = v.get("geometry") or {}
        if v.get("type") not in ("Polygon", "MultiPolygon"):
            raise ValueError("A szektor csak Polygon vagy MultiPolygon lehet")
        return v


class SectorPatch(BaseModel):
    name: str | None = None
    geometry: dict[str, Any] | None = None
    team_id: int | None = None
    clear_team: bool = False
    color: str | None = None


# --- segédek -----------------------------------------------------------------


def _color(c: str | None, fallback: str) -> str:
    return c if c and COLOR_RE.match(c) else fallback


def _get_mission(db: Session, mission_id: int) -> Mission:
    m = db.get(Mission, mission_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "A bevetés nem található")
    return m


def _check_team(db: Session, mission_id: int, team_id: int | None) -> None:
    if team_id is not None:
        t = db.get(Team, team_id)
        if t is None or t.mission_id != mission_id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ismeretlen csapat")


def callsigns(m: Mission) -> dict[int, str | None]:
    teams = {t.id: t.name for t in m.teams}
    return compute_callsigns([
        CallsignInput(p.id, teams.get(p.team_id) if p.team_id else None, roles_from_str(p.roles), p.callsign)
        for p in m.participants
    ])


def _mission_dict(db: Session, m: Mission) -> dict[str, Any]:
    cs = callsigns(m)
    n_points = db.scalar(select(func.count()).select_from(LocationPoint).where(LocationPoint.mission_id == m.id))
    return {
        "id": m.id,
        "name": m.name,
        "status": m.status,
        "started_at": m.started_at,
        "ended_at": m.ended_at,
        "created_by": m.created_by,
        "notes": m.notes,
        "dispatch_channel": m.dispatch_channel,
        "point_count": n_points or 0,
        "teams": [{"id": t.id, "name": t.name, "color": t.color} for t in m.teams],
        "participants": [
            {
                "id": p.id,
                "zello_username": p.zello_username,
                "display_name": p.display_name,
                "color": p.color,
                "team_id": p.team_id,
                "roles": roles_from_str(p.roles),
                "callsign": cs.get(p.id),
                "callsign_override": p.callsign,
            }
            for p in m.participants
        ],
        "sectors": [_sector_dict(s) for s in m.sectors],
        "pois": [_poi_dict(x) for x in m.pois],
    }


def _sector_dict(s: Sector) -> dict[str, Any]:
    return {"id": s.id, "name": s.name, "team_id": s.team_id, "color": s.color, "geometry": json.loads(s.geometry)}


def _add_participants(db: Session, m: Mission, items: list[ParticipantIn]) -> None:
    existing = {p.zello_username for p in m.participants}
    used_colors = {p.color for p in m.participants}
    free = [c for c in PALETTE if c not in used_colors] or PALETTE
    for i, item in enumerate(items):
        if item.zello_username in existing:
            continue
        _check_team(db, m.id, item.team_id)
        db.add(
            Participant(
                mission_id=m.id,
                zello_username=item.zello_username,
                display_name=item.display_name or item.zello_username,
                color=_color(item.color, free[i % len(free)]),
                team_id=item.team_id,
                roles=roles_to_str(item.roles),
            )
        )
        existing.add(item.zello_username)


# --- bevetések ---------------------------------------------------------------


@router.get("/missions")
def list_missions(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    out = []
    for m in db.scalars(select(Mission).order_by(Mission.started_at.desc())):
        n = db.scalar(select(func.count()).select_from(LocationPoint).where(LocationPoint.mission_id == m.id))
        out.append({"id": m.id, "name": m.name, "status": m.status, "started_at": m.started_at,
                    "ended_at": m.ended_at, "participant_count": len(m.participants), "point_count": n or 0})
    return out


@router.get("/missions/active")
def active_mission(db: Session = Depends(get_db)) -> dict[str, Any] | None:
    m = get_active_mission(db)
    return _mission_dict(db, m) if m else None


@router.post("/missions", status_code=201)
def create_mission(
    body: MissionIn, request: Request, db: Session = Depends(get_db), user: AppUser = Depends(current_user)
) -> dict[str, Any]:
    m = Mission(name=body.name.strip(), notes=body.notes, created_by=user.username, started_at=now_ts())
    db.add(m)
    db.flush()
    for i, t in enumerate(body.teams):
        db.add(Team(mission_id=m.id, name=t.name, color=_color(t.color, PALETTE[i % len(PALETTE)])))
    db.flush()
    db.refresh(m)
    _add_participants(db, m, body.participants)
    db.commit()
    db.refresh(m)
    track(db, "mission_create")
    log_event(db, m.id, "mission_start", f"Bevetés indítva: {m.name} ({len(m.participants)} résztvevő)",
              actor=user.username, ts=m.started_at)
    log.info("Bevetés indítva: #%d %r (%d résztvevő) – %s", m.id, m.name, len(m.participants), user.username)
    _log_overlaps(db, m, user.username)
    request.app.state.poller.wake()
    return _mission_dict(db, m)


@router.get("/missions/{mission_id}")
def get_mission(mission_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    return _mission_dict(db, _get_mission(db, mission_id))


@router.patch("/missions/{mission_id}")
def patch_mission(mission_id: int, body: MissionPatch, db: Session = Depends(get_db)) -> dict[str, Any]:
    m = _get_mission(db, mission_id)
    if body.name is not None:
        m.name = body.name.strip()
    if body.notes is not None:
        m.notes = body.notes
    if body.dispatch_channel is not None:
        m.dispatch_channel = body.dispatch_channel.strip() or None
    db.commit()
    return _mission_dict(db, m)


@router.post("/missions/{mission_id}/close")
async def close_mission(
    mission_id: int, request: Request, db: Session = Depends(get_db),
    settings: Settings = Depends(app_settings), user: AppUser = Depends(current_user),
) -> dict[str, Any]:
    m = _get_mission(db, mission_id)
    if m.status != "active":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "A bevetés már le van zárva")
    poller = request.app.state.poller
    await poller.poll_once()  # utolsó pozíciók begyűjtése
    db.expire_all()
    m = _get_mission(db, mission_id)
    m.status = "closed"
    m.ended_at = now_ts()
    db.commit()
    track(db, "mission_close")
    log_event(db, m.id, "mission_close", "Bevetés lezárva", actor=user.username, ts=m.ended_at)
    log.info("Bevetés lezárva: #%d – %s", m.id, user.username)
    backfill = await backfill_history(poller.client, db, m, settings, poller.state)
    try:  # lezáráskor a teljes forgalom listája azonnal bekerül; a hangokat a háttérfolyamat tölti le
        radio = await poller.sync_radio(db, m, max_downloads=0)
        poller.state.radio_available = radio.available
        if radio.available and radio.pending_audio:
            poller.queue_radio(m.id)
    except Exception:  # noqa: BLE001
        log.exception("Rádiónapló szinkron hiba a lezáráskor")
    return {"mission": _mission_dict(db, m), "backfill": backfill}


@router.post("/missions/{mission_id}/backfill")
async def backfill(
    mission_id: int, request: Request, db: Session = Depends(get_db), settings: Settings = Depends(app_settings)
) -> dict[str, Any]:
    m = _get_mission(db, mission_id)
    poller = request.app.state.poller
    track(db, "history_backfill")
    return await backfill_history(poller.client, db, m, settings, poller.state)


@router.delete("/missions/{mission_id}")
def remove_mission(mission_id: int, db: Session = Depends(get_db), user: AppUser = Depends(require_admin),
                   settings: Settings = Depends(app_settings)) -> dict:
    m = _get_mission(db, mission_id)
    n = delete_mission(db, m)
    delete_mission_audio(settings.audio_dir, mission_id)
    track(db, "mission_delete")
    log.info("Bevetés kézzel törölve: #%d (%d pont) – %s", mission_id, n, user.username)
    return {"deleted": True, "points_deleted": n}


# --- résztvevők és csapatok --------------------------------------------------


@router.post("/missions/{mission_id}/participants")
def add_participants(mission_id: int, body: list[ParticipantIn], db: Session = Depends(get_db)) -> dict[str, Any]:
    m = _get_mission(db, mission_id)
    _add_participants(db, m, body)
    db.commit()
    track(db, "participant_add")
    log_event(db, m.id, "participant_add", "Résztvevő(k) hozzáadva: " +
              ", ".join(b.display_name or b.zello_username for b in body))
    db.refresh(m)
    if m.status == "active":
        _log_overlaps(db, m, None)
    return _mission_dict(db, m)


@router.patch("/participants/{pid}")
def patch_participant(pid: int, body: ParticipantPatch, db: Session = Depends(get_db)) -> dict[str, Any]:
    p = db.get(Participant, pid)
    if p is None:
        raise HTTPException(404, "Résztvevő nem található")
    if body.display_name:
        p.display_name = body.display_name
    if body.color:
        p.color = _color(body.color, p.color)
    if body.clear_team:
        p.team_id = None
    elif body.team_id is not None:
        _check_team(db, p.mission_id, body.team_id)
        p.team_id = body.team_id
    if body.roles is not None:
        p.roles = roles_to_str(body.roles)
    if body.callsign is not None:
        p.callsign = body.callsign.strip() or None
    db.commit()
    if body.roles is not None or body.callsign is not None:
        track(db, "role_set")
    return _mission_dict(db, _get_mission(db, p.mission_id))


@router.delete("/participants/{pid}")
def remove_participant(pid: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Résztvevő eltávolítása (a pontjai megmaradnak a bevetés exportjához)."""
    p = db.get(Participant, pid)
    if p is None:
        raise HTTPException(404, "Résztvevő nem található")
    mid = p.mission_id
    db.delete(p)
    db.commit()
    return _mission_dict(db, _get_mission(db, mid))


@router.post("/missions/{mission_id}/teams")
def add_team(mission_id: int, body: TeamIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    m = _get_mission(db, mission_id)
    db.add(Team(mission_id=m.id, name=body.name, color=_color(body.color, PALETTE[len(m.teams) % len(PALETTE)])))
    db.commit()
    track(db, "team_add")
    db.refresh(m)
    return _mission_dict(db, m)


@router.patch("/teams/{tid}")
def patch_team(tid: int, body: TeamPatch, db: Session = Depends(get_db)) -> dict[str, Any]:
    t = db.get(Team, tid)
    if t is None:
        raise HTTPException(404, "Csapat nem található")
    if body.name:
        t.name = body.name
    if body.color:
        t.color = _color(body.color, t.color)
    db.commit()
    return _mission_dict(db, _get_mission(db, t.mission_id))


@router.delete("/teams/{tid}")
def remove_team(tid: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    t = db.get(Team, tid)
    if t is None:
        raise HTTPException(404, "Csapat nem található")
    mid = t.mission_id
    db.delete(t)
    db.commit()
    db.expire_all()
    return _mission_dict(db, _get_mission(db, mid))


# --- szektorok ---------------------------------------------------------------


MAX_SECTOR_VERTICES = 20_000


def _validated_geometry(geom: dict[str, Any]) -> str:
    try:
        g = parse_geometry(geom)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Érvénytelen geometria: {exc}") from exc
    if g.is_empty or g.geom_type not in ("Polygon", "MultiPolygon"):
        raise HTTPException(400, "Érvénytelen vagy üres poligon")
    if shapely.get_num_coordinates(g) > MAX_SECTOR_VERTICES:
        raise HTTPException(400, f"Túl részletes szektor (max. {MAX_SECTOR_VERTICES} töréspont) – egyszerűsítsd")
    from shapely.geometry import mapping

    return json.dumps(mapping(g))


@router.post("/missions/{mission_id}/sectors", status_code=201)
def add_sector(mission_id: int, body: SectorIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    m = _get_mission(db, mission_id)
    _check_team(db, m.id, body.team_id)
    s = Sector(mission_id=m.id, name=body.name, geometry=_validated_geometry(body.geometry), team_id=body.team_id,
               color=_color(body.color, "#3388ff"))
    db.add(s)
    db.commit()
    track(db, "sector_draw")
    return _sector_dict(s)


@router.post("/missions/{mission_id}/sectors/import", status_code=201)
async def import_sectors(
    mission_id: int, file: UploadFile = File(...), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    m = _get_mission(db, mission_id)
    content = await file.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(413, "A fájl túl nagy (max. 5 MB)")
    try:
        parsed = parse_sector_file(file.filename or "upload", content)
    except SectorImportError as exc:
        raise HTTPException(400, str(exc)) from exc
    created = []
    for name, geom in parsed:
        s = Sector(mission_id=m.id, name=name[:100], geometry=json.dumps(geom), color="#3388ff")
        db.add(s)
        created.append(s)
    db.commit()
    track(db, "sector_import")
    return [_sector_dict(s) for s in created]


@router.patch("/sectors/{sid}")
def patch_sector(sid: int, body: SectorPatch, db: Session = Depends(get_db)) -> dict[str, Any]:
    s = db.get(Sector, sid)
    if s is None:
        raise HTTPException(404, "Szektor nem található")
    if body.name:
        s.name = body.name[:100]
    if body.geometry is not None:
        s.geometry = _validated_geometry(body.geometry.get("geometry", body.geometry))
    if body.color:
        s.color = _color(body.color, s.color)
    if body.clear_team:
        s.team_id = None
    elif body.team_id is not None:
        _check_team(db, s.mission_id, body.team_id)
        s.team_id = body.team_id
    db.commit()
    if body.geometry is not None:
        track(db, "sector_edit")
    return _sector_dict(s)


@router.delete("/sectors/{sid}")
def remove_sector(sid: int, db: Session = Depends(get_db)) -> dict:
    s = db.get(Sector, sid)
    if s is None:
        raise HTTPException(404, "Szektor nem található")
    db.delete(s)
    db.commit()
    return {"deleted": True}


# --- fix pontok ---------------------------------------------------------------


class PoiIn(BaseModel):
    kind: str
    name: str | None = Field(default=None, max_length=100)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    note: str | None = Field(default=None, max_length=2000)
    found_by: str | None = Field(default=None, max_length=200)  # nyom: ki találta
    found_at: int | None = Field(default=None, ge=0)  # nyom: mikor (epoch mp)
    client_op_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in POI_KINDS:
            raise ValueError("Ismeretlen ponttípus")
        return v


class PoiPatch(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    note: str | None = Field(default=None, max_length=2000)
    found_by: str | None = Field(default=None, max_length=200)
    found_at: int | None = Field(default=None, ge=0)


def _poi_dict(x: Poi) -> dict[str, Any]:
    return {"id": x.id, "kind": x.kind, "name": x.name, "lat": x.lat, "lon": x.lon, "note": x.note,
            "created_at": x.created_at, "created_by": x.created_by, "found_by": x.found_by, "found_at": x.found_at,
            "photos": [p.id for p in x.photos]}


@router.post("/missions/{mission_id}/pois")
def add_poi(mission_id: int, body: PoiIn, response: Response, db: Session = Depends(get_db),
            user: AppUser = Depends(current_user)) -> dict[str, Any]:
    m = _get_mission(db, mission_id)

    if body.client_op_id:
        existing = db.scalar(select(Poi).where(Poi.mission_id == m.id, Poi.client_op_id == body.client_op_id))
        if existing:
            return _poi_dict(existing)

    label, _icon, _color, unique = POI_KINDS[body.kind]
    if unique and any(x.kind == body.kind for x in m.pois):
        raise HTTPException(409, f"Már van {label} ezen a bevetésen – helyezd át a meglévőt.")

    from sqlalchemy.exc import IntegrityError
    try:
        x = Poi(mission_id=m.id, kind=body.kind, name=(body.name or "").strip() or label, lat=body.lat, lon=body.lon,
                note=body.note, created_by=user.username, found_by=(body.found_by or "").strip() or None,
                found_at=body.found_at, client_op_id=body.client_op_id)
        db.add(x)
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(Poi).where(Poi.mission_id == m.id, Poi.client_op_id == body.client_op_id))
        if existing:
            return _poi_dict(existing)
        raise

    track(db, "poi_add")
    found = f" – találta: {x.found_by}" if x.found_by else ""
    log_event(db, m.id, "poi_add", f"{label}: {x.name}{found}" + (f" ({x.note})" if x.note else ""),
              actor=user.username, lat=x.lat, lon=x.lon)
    log.info("Fix pont: bevetés #%d, %s – %s", m.id, label, user.username)
    response.status_code = 201
    return _poi_dict(x)


@router.patch("/pois/{poi_id}")
def patch_poi(poi_id: int, body: PoiPatch, db: Session = Depends(get_db)) -> dict[str, Any]:
    x = db.get(Poi, poi_id)
    if x is None:
        raise HTTPException(404, "Pont nem található")
    if body.name is not None and body.name.strip():
        x.name = body.name.strip()
    moved = body.lat is not None and body.lon is not None
    if moved:
        x.lat, x.lon = body.lat, body.lon
        log_event(db, x.mission_id, "poi_move", f"{x.name} áthelyezve", lat=x.lat, lon=x.lon, commit=False)
    if body.note is not None:
        x.note = body.note.strip() or None
    if body.found_by is not None:
        x.found_by = body.found_by.strip() or None
    if body.found_at is not None:
        x.found_at = body.found_at or None
    db.commit()
    if moved:
        track(db, "poi_move")
    return _poi_dict(x)


MAX_PHOTOS_PER_POI = 6


@router.post("/pois/{poi_id}/photos", status_code=201)
async def add_poi_photo(poi_id: int, file: UploadFile = File(...), db: Session = Depends(get_db),
                        user: AppUser = Depends(current_user)) -> dict[str, Any]:
    """Fotó a ponthoz (pl. talált tárgy); legfeljebb 6, egyenként max. 5 MB, csak valódi kép."""
    x = db.get(Poi, poi_id)
    if x is None:
        raise HTTPException(404, "Pont nem található")
    data, mime = await read_upload(file, count=len(x.photos), limit=MAX_PHOTOS_PER_POI, what="fotó")
    ph = PoiPhoto(poi_id=x.id, mime=mime, data=data, created_by=user.username)
    db.add(ph)
    db.commit()
    log_event(db, x.mission_id, "poi_photo", f"Fotó: {x.name}", actor=user.username, lat=x.lat, lon=x.lon)
    track(db, "poi_photo")
    return {"id": ph.id, "mime": mime, "size": len(data)}


@router.get("/pois/{poi_id}/photos/{photo_id}")
def get_poi_photo(poi_id: int, photo_id: int, db: Session = Depends(get_db)) -> Response:
    ph = db.get(PoiPhoto, photo_id)
    return image_response(ph if ph and ph.poi_id == poi_id else None, f"pont-{poi_id}-{photo_id}")


@router.delete("/pois/{poi_id}/photos/{photo_id}")
def delete_poi_photo(poi_id: int, photo_id: int, db: Session = Depends(get_db)) -> dict:
    ph = db.get(PoiPhoto, photo_id)
    if ph is None or ph.poi_id != poi_id:
        raise HTTPException(404, "Nem található")
    db.delete(ph)
    db.commit()
    return {"deleted": True}


@router.delete("/pois/{poi_id}")
def remove_poi(poi_id: int, db: Session = Depends(get_db)) -> dict:
    x = db.get(Poi, poi_id)
    if x is None:
        raise HTTPException(404, "Pont nem található")
    log_event(db, x.mission_id, "poi_delete", f"{x.name} törölve", commit=False)
    db.delete(x)
    db.commit()
    return {"deleted": True}


# --- irányítás (célpont kiadása) --------------------------------------------


class AssignmentIn(BaseModel):
    participant_ids: list[int] = []
    team_ids: list[int] = []
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    label: str = Field(default="Célpont", min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=1000)
    poi_id: int | None = None
    send_zello: bool = True


def _assignment_dict(a: Assignment) -> dict[str, Any]:
    return {"id": a.id, "participant_id": a.participant_id, "poi_id": a.poi_id, "lat": a.lat, "lon": a.lon,
            "label": a.label, "note": a.note, "status": a.status, "created_at": a.created_at,
            "created_by": a.created_by, "arrived_at": a.arrived_at, "sent_via_zello": a.sent_via_zello,
            "send_error": a.send_error}


@router.post("/missions/{mission_id}/assignments", status_code=201)
async def create_assignments(
    mission_id: int, body: AssignmentIn, request: Request, db: Session = Depends(get_db),
    settings: Settings = Depends(app_settings), user: AppUser = Depends(current_user),
) -> dict[str, Any]:
    """Kereső(k) / csapat(ok) elküldése egy célpontra; üzenet Zellón (szöveg + helyszín) a címzettnek."""
    m = _get_mission(db, mission_id)
    if m.status != "active":
        raise HTTPException(400, "Csak aktív bevetésben lehet irányítani")
    targets = {p.id: p for p in m.participants if p.id in body.participant_ids or p.team_id in body.team_ids}
    if not targets:
        raise HTTPException(400, "Válassz legalább egy keresőt vagy csapatot")
    if body.poi_id is not None and not any(x.id == body.poi_id for x in m.pois):
        raise HTTPException(400, "Ismeretlen pont")

    w3w_words = None
    w3w = getattr(request.app.state, "w3w", None)
    if w3w is not None:
        try:
            w3w_words = (await w3w.to_words(body.lat, body.lon)).words
        except Exception:  # noqa: BLE001 – a w3w nem kötelező
            w3w_words = None

    cs = callsigns(m)
    latest = md.latest_good_points(db, m.id)
    created: list[tuple[Assignment, Participant, str]] = []
    for p in targets.values():
        for old in m.assignments:
            if old.participant_id == p.id and old.status == "active":
                old.status = "cancelled"  # egy kereső egyszerre egy célra megy
        lp = latest.get(p.zello_username)
        text = build_text(who=cs.get(p.id) or p.display_name, label=body.label, lat=body.lat, lon=body.lon,
                          note=body.note, w3w=w3w_words, from_pos=(lp.lat, lp.lon) if lp else None)
        a = Assignment(mission_id=m.id, participant_id=p.id, poi_id=body.poi_id, lat=body.lat, lon=body.lon,
                       label=body.label, note=body.note, created_by=user.username)
        db.add(a)
        created.append((a, p, text))
    db.commit()

    results: dict[str, dict[str, Any]] = {}
    channel = m.dispatch_channel or settings.zello_dispatch_channel
    dispatcher = getattr(request.app.state, "dispatcher", None)
    zello_targets = [(a, p, t) for a, p, t in created if not p.zello_username.startswith(IMPORT_PREFIX)]
    if body.send_zello and dispatcher is not None and channel and zello_targets:
        addr = f"{body.label}" + (f" ///{w3w_words}" if w3w_words else "")
        res = await dispatcher.send(channel, [DispatchMessage(p.zello_username, t, body.lat, body.lon, addr)
                                              for _, p, t in zello_targets])
        results = {r.username: r.as_dict() for r in res}
        for a, p, _ in zello_targets:
            r = results.get(p.zello_username) or {}
            a.sent_via_zello = bool(r.get("ok"))
            a.send_error = r.get("error")
        db.commit()
    elif body.send_zello:
        reason = ("Nincs beállítva irányítási csatorna" if not channel
                  else "A Zello irányítás nem elérhető")
        for a, _p, _ in zello_targets:
            a.send_error = reason
        db.commit()

    track(db, "dispatch")
    for a, p, _t in created:
        who = label_with_callsign(cs.get(p.id), p.display_name)
        if a.sent_via_zello or not body.send_zello:
            log_event(db, m.id, "dispatch", f"{who} → {a.label}" + (f" ({a.note})" if a.note else "")
                      + ("" if a.sent_via_zello else " [Zello-üzenet nélkül]"),
                      actor=user.username, participant_id=p.id, lat=a.lat, lon=a.lon, commit=False)
        else:
            log_event(db, m.id, "dispatch_failed", f"{who} → {a.label}: {a.send_error or 'nem ment ki Zellón'}",
                      actor=user.username, participant_id=p.id, lat=a.lat, lon=a.lon, commit=False)
    db.commit()
    log.info("Irányítás: bevetés #%d, %d kereső → %s – %s", m.id, len(created), body.label, user.username)
    return {
        "channel": channel,
        "maps_link": maps_link(body.lat, body.lon),
        "nav_links": nav_links(body.lat, body.lon, w3w_words),
        "w3w": w3w_words,
        "assignments": [
            {**_assignment_dict(a), "display": label_with_callsign(cs.get(p.id), p.display_name), "text": t,
             "zello": results.get(p.zello_username)}
            for a, p, t in created
        ],
    }


@router.post("/assignments/{aid}/cancel")
def cancel_assignment(aid: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    a = db.get(Assignment, aid)
    if a is None:
        raise HTTPException(404, "Feladat nem található")
    if a.status == "active":
        a.status = "cancelled"
        db.commit()
        track(db, "dispatch_cancel")
        log_event(db, a.mission_id, "dispatch_cancel", f"Visszavonva: {a.label}", participant_id=a.participant_id)
    return _assignment_dict(a)


@router.get("/zello/channels")
async def zello_channels(request: Request) -> list[str]:
    try:
        return await request.app.state.zello.list_channels()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"A Zello csatornák nem kérdezhetők le: {exc}") from exc


# --- utólagos nyomvonal-import ----------------------------------------------

IMPORT_PREFIX = "import:"
DRONE_PREFIX = "import:dron:"


def drone_buffers(m: Mission, settings: Settings) -> dict[str, float]:
    return {p.zello_username: settings.drone_coverage_buffer_m for p in m.participants
            if p.zello_username.startswith(DRONE_PREFIX)}


@router.post("/missions/{mission_id}/tracks/import", status_code=201)
async def import_track(
    mission_id: int,
    file: UploadFile = File(...),
    participant_id: int | None = Form(default=None),
    new_name: str | None = Form(default=None, max_length=200),
    drone: bool = Form(default=False),
    db: Session = Depends(get_db),
    settings: Settings = Depends(app_settings),
    user: AppUser = Depends(current_user),
) -> dict[str, Any]:
    """GPX/FIT nyomvonal hozzáadása egy résztvevőhöz (vagy új, nem Zellós személyhez)."""
    m = _get_mission(db, mission_id)
    content = await file.read(MAX_FILE_BYTES + 1)
    try:
        points = parse_track_file(file.filename or "upload", content)
    except TrackImportError as exc:
        raise HTTPException(400, str(exc)) from exc

    if drone:
        name = (new_name or "").strip() or "Drón"
        uname = DRONE_PREFIX + re.sub(r"\s+", "_", name.lower())[:70]
        p = db.scalar(select(Participant).where(Participant.mission_id == m.id, Participant.zello_username == uname))
        if p is None:
            p = Participant(mission_id=m.id, zello_username=uname, display_name=f"🚁 {name}", color="#37474f",
                            roles="drone")
            db.add(p)
            db.commit()
    elif participant_id is not None:
        p = db.get(Participant, participant_id)
        if p is None or p.mission_id != m.id:
            raise HTTPException(400, "Ismeretlen résztvevő")
    elif new_name and new_name.strip():
        name = new_name.strip()
        uname = IMPORT_PREFIX + re.sub(r"\s+", "_", name.lower())[:80]
        p = db.scalar(select(Participant).where(Participant.mission_id == m.id, Participant.zello_username == uname))
        if p is None:
            used = {x.color for x in m.participants}
            free = [c for c in PALETTE if c not in used] or PALETTE
            p = Participant(mission_id=m.id, zello_username=uname, display_name=name, color=free[0])
            db.add(p)
            db.commit()
    else:
        raise HTTPException(400, "Válassz résztvevőt, vagy adj meg nevet")

    res = ingest_locations(
        db, m, to_locations(points, p.zello_username, p.display_name),
        accuracy_threshold_m=settings.accuracy_threshold_m, accuracy_mode=settings.accuracy_mode, source="import",
    )
    track(db, "track_import")
    log_event(db, m.id, "track_import", f"{p.display_name}: {res.inserted} pont importálva ({file.filename})",
              actor=user.username, participant_id=p.id)
    first, last = points[0].ts, points[-1].ts
    log.info("Nyomvonal importálva: bevetés #%d, %s: %d új pont (%d időablakon kívül) – %s",
             m.id, p.display_name, res.inserted, res.ignored_out_of_window, user.username)
    return {
        "participant": {"id": p.id, "zello_username": p.zello_username, "display_name": p.display_name},
        "points_in_file": len(points),
        "inserted": res.inserted,
        "duplicates": res.duplicates,
        "outside_mission_window": res.ignored_out_of_window,
        "file_start": first,
        "file_end": last,
    }


# --- élő adatok --------------------------------------------------------------


def _log_overlaps(db: Session, m: Mission, actor: str | None) -> None:
    for user, others in overlapping_participants(db, m).items():
        log_event(db, m.id, "overlap", f"{user} egy másik aktív bevetésben is résztvevő: {', '.join(others)}",
                  actor=actor)


def _overlap_alerts(db: Session, m: Mission) -> list[dict]:
    names = {p.zello_username: p.display_name for p in m.participants}
    return [{"kind": "overlap", "severity": "warning", "username": u, "display_name": names.get(u, u),
             "message": f"Egyszerre másik aktív bevetésben is résztvevő: {', '.join(others)} – "
                        "a pozíciói mindkét bevetésbe bekerülnek", "since": None}
            for u, others in sorted(overlapping_participants(db, m).items())]


def _alerts(db: Session, m: Mission, settings: Settings, latest: dict[str, LocationPoint], now: int) -> list[dict]:
    if m.status != "active":
        return []
    good = md.latest_good_points(db, m.id)
    team_sectors: dict[int, list] = {}
    for s in m.sectors:
        if s.team_id is not None:
            team_sectors.setdefault(s.team_id, []).append(parse_geometry(s.geometry))
    cs = callsigns(m)
    snaps = []
    for p in m.participants:
        if p.zello_username.startswith(IMPORT_PREFIX):
            continue  # utólag importált, nem élőben követett személy
        lp, gp = latest.get(p.zello_username), good.get(p.zello_username)
        snaps.append(
            SearcherSnapshot(
                username=p.zello_username,
                display_name=label_with_callsign(cs.get(p.id), p.display_name),
                team_id=p.team_id,
                last_ts=lp.ts if lp else None,
                battery=lp.battery if lp else None,
                good_lat=gp.lat if gp else None,
                good_lon=gp.lon if gp else None,
                good_accuracy=gp.accuracy if gp else None,
            )
        )
    return _overlap_alerts(db, m) + [
        a.as_dict()
        for a in evaluate_alerts(
            snaps,
            team_sectors,
            now=now,
            mission_started_at=m.started_at,
            no_report_minutes=settings.alert_no_report_minutes,
            low_battery_percent=settings.low_battery_percent,
        )
    ]


@router.get("/missions/{mission_id}/live")
def live(mission_id: int, db: Session = Depends(get_db), settings: Settings = Depends(app_settings)) -> dict[str, Any]:
    m = _get_mission(db, mission_id)
    now = int(time.time())
    if m.status == "active":
        for a in check_arrivals(db, m.id, settings.arrival_radius_m):
            log_arrival(db, a)
    latest = md.latest_points(db, m.id)
    cs = callsigns(m)
    good = md.latest_good_points(db, m.id)
    by_pid = {p.id: p for p in m.participants}
    assignments = []
    for a in m.assignments:
        if a.status == "cancelled":
            continue
        p = by_pid.get(a.participant_id)
        gp = good.get(p.zello_username) if p else None
        assignments.append({**_assignment_dict(a), "username": p.zello_username if p else None,
                            "remaining_m": round(distance_m(gp.lat, gp.lon, a.lat, a.lon)) if gp else None})
    searchers = []
    for p in m.participants:
        lp = latest.get(p.zello_username)
        item: dict[str, Any] = {
            "username": p.zello_username,
            "display_name": p.display_name,
            "color": p.color,
            "team_id": p.team_id,
            "callsign": cs.get(p.id),
            "roles": roles_from_str(p.roles),
            "last": None,
            "age_s": None,
            "stale": True,
        }
        if lp is not None:
            age = now - lp.ts
            item.update(
                last={
                    "ts": lp.ts, "lat": lp.lat, "lon": lp.lon, "accuracy": lp.accuracy, "battery": lp.battery,
                    "speed": lp.speed, "heading": lp.heading, "altitude": lp.altitude, "status": lp.status,
                    "low_accuracy": lp.low_accuracy,
                },
                age_s=age,
                stale=age > settings.stale_minutes * 60,
            )
        searchers.append(item)
    return {"server_time": now, "mission_status": m.status, "searchers": searchers, "assignments": assignments,
            "alerts": _alerts(db, m, settings, latest, now)}


@router.get("/missions/{mission_id}/tracks")
def tracks(mission_id: int, since: int | None = Query(default=None), db: Session = Depends(get_db)) -> dict[str, Any]:
    """Pontok felhasználónként: [ts, lat, lon, accuracy, low_accuracy(0/1)]. ``since`` = csak az újabbak."""
    _get_mission(db, mission_id)
    q = select(LocationPoint.username, LocationPoint.ts, LocationPoint.lat, LocationPoint.lon,
               LocationPoint.accuracy, LocationPoint.low_accuracy).where(LocationPoint.mission_id == mission_id)
    if since is not None:
        # received_at alapján, hogy a később pótolt (history) pontok is megérkezzenek
        q = q.where(LocationPoint.received_at > since)
    users: dict[str, list] = {}
    for u, ts, lat, lon, acc, low in db.execute(q.order_by(LocationPoint.ts)):
        users.setdefault(u, []).append([ts, round(lat, 7), round(lon, 7), acc, 1 if low else 0])
    return {"server_time": int(time.time()), "users": users}


@router.get("/missions/{mission_id}/coverage")
def coverage(
    mission_id: int,
    until: int | None = Query(default=None),
    buffer_m: float | None = Query(default=None, ge=1, le=500),
    db: Session = Depends(get_db),
    settings: Settings = Depends(app_settings),
) -> dict[str, Any]:
    m = _get_mission(db, mission_id)
    res = compute_coverage(
        md.load_tracks(db, m.id, until=until),
        md.sector_geoms(m.sectors),
        buffer_m=buffer_m or settings.coverage_buffer_m,
        max_gap_m=settings.coverage_max_gap_m,
        buffer_by_user=drone_buffers(m, settings),
    )
    return {"coverage": res.geojson(), "area_m2": round(res.area_m2), "sectors": res.sectors,
            "buffer_m": buffer_m or settings.coverage_buffer_m}


@router.get("/missions/{mission_id}/alerts")
def alerts(mission_id: int, db: Session = Depends(get_db), settings: Settings = Depends(app_settings)) -> list[dict]:
    m = _get_mission(db, mission_id)
    return _alerts(db, m, settings, md.latest_points(db, m.id), int(time.time()))


# --- export ------------------------------------------------------------------


def build_export(db: Session, m: Mission, settings: Settings, buffer_m: float | None = None) -> ExportData:
    buf = buffer_m or settings.coverage_buffer_m
    trk = md.load_tracks(db, m.id)
    sec_geoms = md.sector_geoms(m.sectors)
    cov = compute_coverage(trk, sec_geoms, buffer_m=buf, max_gap_m=settings.coverage_max_gap_m,
                           buffer_by_user=drone_buffers(m, settings))
    pct = {row["id"]: row["covered_percent"] for row in cov.sectors}
    teams = {t.id: t.name for t in m.teams}
    parts = {p.zello_username: p for p in m.participants}
    cs = callsigns(m)
    tracks_out = []
    for user, pts in sorted(trk.items()):
        p = parts.get(user)
        tracks_out.append(
            ExportTrack(
                username=user,
                display_name=label_with_callsign(cs.get(p.id), p.display_name) if p else user,
                color=p.color if p else "#555555",
                team=teams.get(p.team_id) if p and p.team_id else None,
                points=pts,
            )
        )
    sectors_out = [
        ExportSector(name=s.name, color=s.color, team=teams.get(s.team_id) if s.team_id else None,
                     geometry=g, covered_percent=pct.get(s.id))
        for s, (_, _, g) in zip(m.sectors, sec_geoms, strict=True)
    ]
    return ExportData(
        mission_name=m.name, started_at=m.started_at, ended_at=m.ended_at, tracks=tracks_out,
        sectors=sectors_out, coverage=cov.geometry_wgs, buffer_m=buf, max_gap_m=settings.coverage_max_gap_m,
        pois=[ExportPoi(name=x.name, kind_label=POI_KINDS.get(x.kind, POI_KINDS["other"])[0],
                        color=POI_KINDS.get(x.kind, POI_KINDS["other"])[2], lat=x.lat, lon=x.lon,
                        note=_poi_export_note(x))
              for x in m.pois],
    )


def _poi_export_note(x: Poi) -> str | None:
    """Megjegyzés az exporthoz; nyomnál a „ki találta / mikor” is (#2)."""
    parts = []
    if x.found_by:
        parts.append(f"Találta: {x.found_by}")
    if x.found_at:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        parts.append("Időpont: " + datetime.fromtimestamp(x.found_at, ZoneInfo("Europe/Budapest")).strftime("%Y-%m-%d %H:%M"))
    if x.photos:
        parts.append(f"{len(x.photos)} fotó")
    if x.note:
        parts.append(x.note)
    return " · ".join(parts) or None


def _slug(name: str) -> str:
    import unicodedata

    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:60] or "bevetes"


@router.get("/missions/{mission_id}/export.{fmt}")
def export(
    mission_id: int,
    fmt: str,
    buffer_m: float | None = Query(default=None, ge=1, le=500),
    db: Session = Depends(get_db),
    settings: Settings = Depends(app_settings),
) -> Response:
    m = _get_mission(db, mission_id)
    data = build_export(db, m, settings, buffer_m)
    if fmt in ("gpx", "kml", "geojson"):
        track(db, f"export_{fmt}")
    if fmt == "gpx":
        body, mime = to_gpx(data), "application/gpx+xml"
    elif fmt == "kml":
        body, mime = to_kml(data), "application/vnd.google-earth.kml+xml"
    elif fmt == "geojson":
        body, mime = to_geojson(data), "application/geo+json"
    else:
        raise HTTPException(400, "Ismeretlen formátum (gpx, kml, geojson)")
    fname = f"{_slug(m.name)}_{time.strftime('%Y%m%d', time.gmtime(m.started_at))}.{fmt}"
    return Response(body, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{fname}"'})
