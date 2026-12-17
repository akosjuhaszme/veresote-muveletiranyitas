"""Bevetés eseménynapló."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models import MissionEvent, now_ts

log = logging.getLogger(__name__)

EVENT_KINDS: dict[str, tuple[str, str]] = {
    # kulcs → (megnevezés, ikon)
    "mission_start": ("Bevetés indítása", "▶"),
    "mission_close": ("Bevetés lezárása", "⏹"),
    "participant_add": ("Résztvevő hozzáadva", "👤"),
    "dispatch": ("Irányítás", "🎯"),
    "dispatch_failed": ("Irányítás – nem ment ki", "⚠"),
    "arrival": ("Megérkezett", "✅"),
    "dispatch_cancel": ("Irányítás visszavonva", "↩"),
    "poi_add": ("Pont lerakva", "📍"),
    "poi_move": ("Pont áthelyezve", "📍"),
    "poi_delete": ("Pont törölve", "📍"),
    "track_import": ("Nyomvonal importálva", "📥"),
    "sector_add": ("Szektor", "▭"),
    "note": ("Bejegyzés", "📝"),
}


def log_event(db: Session, mission_id: int, kind: str, text: str, *, actor: str | None = None,
              participant_id: int | None = None, lat: float | None = None, lon: float | None = None,
              ts: int | None = None, client_op_id: str | None = None, commit: bool = True) -> MissionEvent:
    ev = MissionEvent(mission_id=mission_id, kind=kind, text=text[:2000], actor=actor, participant_id=participant_id,
                      lat=lat, lon=lon, ts=ts if ts is not None else now_ts(), client_op_id=client_op_id)
    db.add(ev)
    if commit:
        db.commit()
    return ev
