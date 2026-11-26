"""Riasztások: nincs jelentés, alacsony akku, kereső kilépett a szektorából."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass

from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

from app.services.coverage import LocalProjection


@dataclass(frozen=True)
class Alert:
    kind: str  # no_report | low_battery | out_of_sector
    severity: str  # warning | critical
    username: str
    display_name: str
    message: str
    since: int | None = None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SearcherSnapshot:
    username: str
    display_name: str
    team_id: int | None
    last_ts: int | None
    battery: float | None
    good_lat: float | None = None
    good_lon: float | None = None
    good_accuracy: float | None = None


def _minutes(sec: float) -> int:
    return int(sec // 60)


def evaluate_alerts(
    searchers: Sequence[SearcherSnapshot],
    team_sectors: Mapping[int, Sequence[BaseGeometry]],
    *,
    now: int,
    mission_started_at: int,
    no_report_minutes: int,
    low_battery_percent: float,
    sector_tolerance_m: float = 20.0,
) -> list[Alert]:
    alerts: list[Alert] = []
    proj: LocalProjection | None = None
    for s in searchers:
        # 1) nincs jelentés
        ref = s.last_ts if s.last_ts is not None else mission_started_at
        age = now - ref
        if age > no_report_minutes * 60:
            msg = (
                f"Nincs jelentés {_minutes(age)} perce"
                if s.last_ts is not None
                else f"Még nem jelentett ({_minutes(age)} perce indult a bevetés)"
            )
            alerts.append(
                Alert("no_report", "critical" if age > 2 * no_report_minutes * 60 else "warning",
                      s.username, s.display_name, msg, s.last_ts)
            )
        # 2) akku
        if s.battery is not None and s.battery < low_battery_percent:
            alerts.append(
                Alert("low_battery", "critical" if s.battery < low_battery_percent / 2 else "warning",
                      s.username, s.display_name, f"Alacsony akkumulátor: {int(s.battery)}%", s.last_ts)
            )
        # 3) szektor elhagyása
        sectors = team_sectors.get(s.team_id) if s.team_id is not None else None
        if sectors and s.good_lat is not None and s.good_lon is not None:
            if proj is None:
                proj = LocalProjection.for_point(s.good_lat, s.good_lon)
            pt = Point(proj.xy(s.good_lat, s.good_lon))
            tol = sector_tolerance_m + min(s.good_accuracy or 0.0, 50.0)
            dists = [proj.to_m(g).distance(pt) for g in sectors]
            d = min(dists)
            if d > tol:
                alerts.append(
                    Alert("out_of_sector", "warning", s.username, s.display_name,
                          f"Kilépett a csapata szektorából (~{int(d)} m-re)", s.last_ts)
                )
    order = {"critical": 0, "warning": 1}
    alerts.sort(key=lambda a: (order.get(a.severity, 2), a.display_name))
    return alerts
