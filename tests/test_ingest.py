"""Pontszűrés és deduplikálás."""

from __future__ import annotations

from sqlalchemy import func, select

from app.models import LocationPoint
from app.services.ingest import classify_accuracy, ingest_locations
from app.zello.base import ZelloLocation, parse_location

T0 = 1_700_000_000


def loc(user: str, ts: int, acc: float | None = 5.0, lat: float = 47.65) -> ZelloLocation:
    return ZelloLocation(username=user, display_name=user, latitude=lat, longitude=19.28, last_report=ts, accuracy=acc)


def count(db) -> int:
    return db.scalar(select(func.count()).select_from(LocationPoint))


def test_duplicates_same_last_report_not_saved(db, mission) -> None:
    r1 = ingest_locations(db, mission, [loc("anna", T0 + 10), loc("bela", T0 + 10)], accuracy_threshold_m=50, now=T0 + 20)
    assert r1.inserted == 2
    # ugyanaz a lastReport újra (a Zello addig ugyanazt adja vissza, amíg nincs új jelentés)
    r2 = ingest_locations(db, mission, [loc("anna", T0 + 10), loc("bela", T0 + 40)], accuracy_threshold_m=50, now=T0 + 50)
    assert r2.inserted == 1 and r2.duplicates == 1
    assert count(db) == 3


def test_duplicates_within_batch(db, mission) -> None:
    r = ingest_locations(db, mission, [loc("anna", T0 + 5), loc("anna", T0 + 5)], accuracy_threshold_m=50, now=T0 + 10)
    assert r.inserted == 1 and r.duplicates == 1


def test_only_participants_saved(db, mission) -> None:
    r = ingest_locations(db, mission, [loc("anna", T0 + 5), loc("idegen", T0 + 5)], accuracy_threshold_m=50, now=T0 + 10)
    assert r.inserted == 1 and r.ignored_not_participant == 1


def test_points_outside_mission_window_ignored(db, mission) -> None:
    r = ingest_locations(db, mission, [loc("anna", T0 - 60)], accuracy_threshold_m=50, now=T0 + 10)
    assert r.inserted == 0 and r.ignored_out_of_window == 1
    mission.ended_at = T0 + 100
    r = ingest_locations(db, mission, [loc("anna", T0 + 200)], accuracy_threshold_m=50, now=T0 + 300)
    assert r.inserted == 0 and r.ignored_out_of_window == 1


def test_low_accuracy_flagged(db, mission) -> None:
    r = ingest_locations(db, mission, [loc("anna", T0 + 5, acc=120), loc("anna", T0 + 35, acc=8)],
                         accuracy_threshold_m=50, accuracy_mode="flag", now=T0 + 40)
    assert r.inserted == 2 and r.low_accuracy == 1
    flags = dict(db.execute(select(LocationPoint.ts, LocationPoint.low_accuracy)).all())
    assert flags == {T0 + 5: True, T0 + 35: False}


def test_low_accuracy_dropped(db, mission) -> None:
    r = ingest_locations(db, mission, [loc("anna", T0 + 5, acc=120)], accuracy_threshold_m=50, accuracy_mode="drop", now=T0 + 10)
    assert r.inserted == 0 and r.dropped_accuracy == 1


def test_classify_accuracy() -> None:
    assert classify_accuracy(51, 50) is True
    assert classify_accuracy(50, 50) is False
    assert classify_accuracy(None, 50) is False


def test_parse_location_rejects_bad_coords() -> None:
    assert parse_location({"username": "a", "latitude": 0, "longitude": 0, "lastReport": 1}) is None
    assert parse_location({"username": "a", "latitude": "x", "longitude": 19, "lastReport": 1}) is None
    assert parse_location({"username": "a", "latitude": 47.6, "longitude": 19.2}) is None
    p = parse_location({"username": "a", "latitude": "47.6", "longitude": "19.2", "lastReport": "100", "batteryLevel": "55"})
    assert p is not None and p.battery_level == 55 and p.last_report == 100
