"""Lefedettség-számítás."""

from __future__ import annotations

import math

import pytest
from shapely.geometry import box

from app.services.alerts import SearcherSnapshot, evaluate_alerts
from app.services.coverage import LocalProjection, compute_coverage, split_track, utm_epsg

LAT0, LON0 = 47.65, 19.28
M_LAT = 111_320.0
M_LON = 111_320.0 * math.cos(math.radians(LAT0))


def ll(x: float, y: float) -> tuple[float, float]:
    """Lokális méter → (lat, lon)."""
    return LAT0 + y / M_LAT, LON0 + x / M_LON


def sector_m(x0: float, y0: float, x1: float, y1: float):
    (la0, lo0), (la1, lo1) = ll(x0, y0), ll(x1, y1)
    return box(lo0, la0, lo1, la1)


def test_utm_zone_for_veresegyhaz() -> None:
    assert utm_epsg(LAT0, LON0) == 32634


def test_straight_line_buffer_area() -> None:
    # 200 m-es egyenes, 15 m puffer → ~ 200*30 + pi*15^2
    tracks = {"a": [(i, *ll(i * 10.0, 0)) for i in range(21)]}
    res = compute_coverage(tracks, [], buffer_m=15, max_gap_m=300)
    expected = 200 * 30 + math.pi * 15**2
    assert res.area_m2 == pytest.approx(expected, rel=0.03)


def test_overlapping_tracks_are_unioned() -> None:
    line = [(i, *ll(i * 10.0, 0)) for i in range(21)]
    one = compute_coverage({"a": line}, [], buffer_m=15, max_gap_m=300)
    two = compute_coverage({"a": line, "b": [(t, la + 1e-6, lo) for t, la, lo in line]}, [], buffer_m=15, max_gap_m=300)
    assert two.area_m2 == pytest.approx(one.area_m2, rel=0.01)


def test_sector_percent_lawnmower() -> None:
    # 100x100 m szektor, 30 m-enként vízszintes sávok 15 m pufferrel → teljes lefedettség
    pts, t = [], 0
    for k, y in enumerate((15, 45, 75, 105)):
        xs = range(0, 101, 10) if k % 2 == 0 else range(100, -1, -10)
        for x in xs:
            pts.append((t, *ll(float(x), float(y) - 10)))
            t += 1
    sec = sector_m(0, 0, 100, 100)
    res = compute_coverage({"a": pts}, [(1, "S1", sec)], buffer_m=15, max_gap_m=300)
    assert res.sectors[0]["covered_percent"] >= 99.0
    assert res.sectors[0]["area_m2"] == pytest.approx(10_000, rel=0.02)


def test_sector_percent_half() -> None:
    # Függőleges vonal a szektor közepén, puffer = negyed szélesség → ~50%
    sec = sector_m(0, 0, 100, 100)
    pts = [(i, *ll(50.0, -50 + i * 10.0)) for i in range(21)]
    res = compute_coverage({"a": pts}, [(1, "S", sec)], buffer_m=25, max_gap_m=300)
    assert res.sectors[0]["covered_percent"] == pytest.approx(50.0, abs=1.5)


def test_large_gap_splits_track() -> None:
    proj = LocalProjection.for_point(LAT0, LON0)
    pts = [(0, *ll(0, 0)), (1, *ll(10, 0)), (2, *ll(1000, 0)), (3, *ll(1010, 0))]
    segs = split_track(pts, proj, max_gap_m=300)
    assert [len(s) for s in segs] == [2, 2]
    res = compute_coverage({"a": pts}, [], buffer_m=15, max_gap_m=300)
    # a két szakasz közti 990 m-t nem számoljuk bejártnak
    assert res.area_m2 < 2 * (10 * 30 + math.pi * 225) * 1.05


def test_empty_coverage() -> None:
    res = compute_coverage({}, [(1, "S", sector_m(0, 0, 50, 50))], buffer_m=15, max_gap_m=300)
    assert res.area_m2 == 0 and res.sectors[0]["covered_percent"] == 0
    assert res.geojson()["geometry"] is None


def test_alerts() -> None:
    now = 1_700_010_000
    sec = sector_m(0, 0, 100, 100)
    in_lat, in_lon = ll(50, 50)
    out_lat, out_lon = ll(400, 50)
    snaps = [
        SearcherSnapshot("ok", "Ok", 1, now - 30, 80, in_lat, in_lon, 5),
        SearcherSnapshot("silent", "Silent", None, now - 15 * 60, 80),
        SearcherSnapshot("lowbat", "Lowbat", None, now - 10, 15),
        SearcherSnapshot("out", "Out", 1, now - 10, 90, out_lat, out_lon, 5),
        SearcherSnapshot("never", "Never", None, None, None),
    ]
    alerts = evaluate_alerts(snaps, {1: [sec]}, now=now, mission_started_at=now - 3600,
                             no_report_minutes=10, low_battery_percent=20)
    kinds = {(a.username, a.kind) for a in alerts}
    assert kinds == {("silent", "no_report"), ("lowbat", "low_battery"), ("out", "out_of_sector"), ("never", "no_report")}


def test_default_walking_buffer_is_narrow() -> None:
    """Gyalogos keresőnél a bejárt sáv alapból keskeny (2–3 m oldalanként), a drónnál szélesebb (#8)."""
    from tests.conftest import make_settings

    s = make_settings()
    assert s.coverage_buffer_m == 3.0
    assert s.drone_coverage_buffer_m > s.coverage_buffer_m
