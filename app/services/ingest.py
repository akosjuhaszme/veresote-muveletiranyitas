"""Pozíciók szűrése, deduplikálása és mentése."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import LocationPoint, Mission, Participant, now_ts
from app.zello.base import ZelloLocation

log = logging.getLogger(__name__)


@dataclass
class IngestResult:
    inserted: int = 0
    duplicates: int = 0
    low_accuracy: int = 0
    dropped_accuracy: int = 0
    ignored_not_participant: int = 0
    ignored_out_of_window: int = 0
    per_user: dict[str, int] = field(default_factory=dict)


def classify_accuracy(accuracy: float | None, threshold_m: float) -> bool:
    """True, ha a pont rossz pontosságú. Ismeretlen pontosság nem számít rossznak."""
    return accuracy is not None and accuracy > threshold_m


def ingest_locations(
    db: Session,
    mission: Mission,
    locations: Iterable[ZelloLocation],
    *,
    accuracy_threshold_m: float,
    accuracy_mode: str = "flag",
    source: str = "poll",
    now: int | None = None,
) -> IngestResult:
    """Elmenti egy bevetés résztvevőinek új pontjait.

    * Csak a bevetés résztvevőinek pontjait menti (adatvédelem).
    * Csak a bevetés időablakába eső pontokat menti (kezdés ≤ ts ≤ zárás/most).
    * Azonos (bevetés, felhasználó, lastReport) kombinációt nem ment újra.
    * ``accuracy_mode="flag"`` → rossz pontosságú pont jelölve kerül be; ``"drop"`` → kimarad.
    """
    res = IngestResult()
    participants = set(
        db.scalars(select(Participant.zello_username).where(Participant.mission_id == mission.id)).all()
    )
    upper = mission.ended_at if mission.ended_at is not None else (now if now is not None else now_ts()) + 120

    candidates: dict[tuple[str, int], ZelloLocation] = {}
    for loc in locations:
        if loc.username not in participants:
            res.ignored_not_participant += 1
            continue
        if not (mission.started_at <= loc.last_report <= upper):
            res.ignored_out_of_window += 1
            continue
        key = (loc.username, loc.last_report)
        if key in candidates:
            res.duplicates += 1
            continue
        candidates[key] = loc

    if not candidates:
        return res

    users = {u for u, _ in candidates}
    min_ts = min(ts for _, ts in candidates)
    existing = set(
        db.execute(
            select(LocationPoint.username, LocationPoint.ts).where(
                LocationPoint.mission_id == mission.id,
                LocationPoint.username.in_(users),
                LocationPoint.ts >= min_ts,
            )
        ).all()
    )

    rows = []
    for (user, ts), loc in candidates.items():
        if (user, ts) in existing:
            res.duplicates += 1
            continue
        low = classify_accuracy(loc.accuracy, accuracy_threshold_m)
        if low and accuracy_mode == "drop":
            res.dropped_accuracy += 1
            continue
        if low:
            res.low_accuracy += 1
        rows.append(
            {
                "mission_id": mission.id,
                "username": user,
                "ts": ts,
                "lat": loc.latitude,
                "lon": loc.longitude,
                "accuracy": loc.accuracy,
                "speed": loc.speed,
                "heading": loc.heading,
                "altitude": loc.altitude,
                "battery": loc.battery_level,
                "status": loc.status,
                "low_accuracy": low,
                "source": source,
                "received_at": now if now is not None else now_ts(),
            }
        )
        res.per_user[user] = res.per_user.get(user, 0) + 1

    for i in range(0, len(rows), 500):
        chunk = rows[i : i + 500]
        stmt = sqlite_insert(LocationPoint).values(chunk).on_conflict_do_nothing(
            index_elements=["mission_id", "username", "ts"]
        )
        result = db.execute(stmt)
        inserted = result.rowcount if result.rowcount is not None and result.rowcount >= 0 else len(chunk)
        res.duplicates += len(chunk) - inserted
        res.inserted += inserted
    if rows:
        db.commit()
    return res
