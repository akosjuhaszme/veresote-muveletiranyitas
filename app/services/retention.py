"""GDPR: megőrzési idő utáni automatikus törlés."""

from __future__ import annotations

import asyncio
import logging
import time

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import LocationPoint, Mission

log = logging.getLogger(__name__)


def delete_mission(db: Session, mission: Mission) -> int:
    """Bevetés törlése minden pontjával, szektorával, csapatával együtt. Visszaadja a törölt pontok számát."""
    n = db.execute(delete(LocationPoint).where(LocationPoint.mission_id == mission.id)).rowcount or 0
    db.delete(mission)
    db.commit()
    return n


def purge_expired(db: Session, retention_days: int, *, now: int | None = None, audio_dir: str | None = None) -> int:
    """A megőrzési időnél régebben lezárt bevetések törlése. Visszaadja a törölt bevetések számát."""
    cutoff = (now if now is not None else int(time.time())) - retention_days * 86400
    expired = list(
        db.scalars(select(Mission).where(Mission.status == "closed", Mission.ended_at.is_not(None), Mission.ended_at < cutoff))
    )
    for m in expired:
        mid = m.id
        points = delete_mission(db, m)
        if audio_dir:
            from app.services.radiolog import delete_mission_audio

            delete_mission_audio(audio_dir, mid)
        log.info("Megőrzési idő lejárt: bevetés #%d törölve (%d pont)", m.id, points)
    return len(expired)


async def retention_loop(sessions: sessionmaker[Session], retention_days: int, interval_s: int = 6 * 3600,
                         audio_dir: str | None = None) -> None:
    while True:
        try:
            with sessions() as db:
                purge_expired(db, retention_days, audio_dir=audio_dir)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("Hiba a megőrzési takarítás közben")
        await asyncio.sleep(interval_s)
