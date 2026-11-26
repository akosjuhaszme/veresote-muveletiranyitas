"""Bevetés-adatok lekérése az adatbázisból a számításokhoz/exporthoz."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import LocationPoint, Mission, Sector
from app.services.coverage import TrackPoint, parse_geometry


def load_tracks(
    db: Session, mission_id: int, *, until: int | None = None, include_low_accuracy: bool = False
) -> dict[str, list[TrackPoint]]:
    q = select(LocationPoint.username, LocationPoint.ts, LocationPoint.lat, LocationPoint.lon).where(
        LocationPoint.mission_id == mission_id
    )
    if not include_low_accuracy:
        q = q.where(LocationPoint.low_accuracy.is_(False))
    if until is not None:
        q = q.where(LocationPoint.ts <= until)
    tracks: dict[str, list[TrackPoint]] = defaultdict(list)
    for user, ts, lat, lon in db.execute(q.order_by(LocationPoint.username, LocationPoint.ts)):
        tracks[user].append((ts, lat, lon))
    return dict(tracks)


def load_sectors(db: Session, mission_id: int) -> list[Sector]:
    return list(db.scalars(select(Sector).where(Sector.mission_id == mission_id).order_by(Sector.id)))


def sector_geoms(sectors: list[Sector]):  # type: ignore[no-untyped-def]
    return [(s.id, s.name, parse_geometry(s.geometry)) for s in sectors]


def latest_points(db: Session, mission_id: int) -> dict[str, LocationPoint]:
    """Felhasználónként a legutolsó pont (rossz pontosságúak is: az is életjel)."""
    sub = (
        select(LocationPoint.username, func.max(LocationPoint.ts).label("mts"))
        .where(LocationPoint.mission_id == mission_id)
        .group_by(LocationPoint.username)
        .subquery()
    )
    q = select(LocationPoint).join(
        sub, (LocationPoint.username == sub.c.username) & (LocationPoint.ts == sub.c.mts)
    ).where(LocationPoint.mission_id == mission_id)
    return {p.username: p for p in db.scalars(q)}


def latest_good_points(db: Session, mission_id: int) -> dict[str, LocationPoint]:
    sub = (
        select(LocationPoint.username, func.max(LocationPoint.ts).label("mts"))
        .where(LocationPoint.mission_id == mission_id, LocationPoint.low_accuracy.is_(False))
        .group_by(LocationPoint.username)
        .subquery()
    )
    q = select(LocationPoint).join(
        sub, (LocationPoint.username == sub.c.username) & (LocationPoint.ts == sub.c.mts)
    ).where(LocationPoint.mission_id == mission_id)
    return {p.username: p for p in db.scalars(q)}


def mission_or_none(db: Session, mission_id: int) -> Mission | None:
    return db.get(Mission, mission_id)
