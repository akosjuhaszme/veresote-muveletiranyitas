"""Lefedettség-számítás: a nyomvonalak köré húzott puffer és a szektorok lefedettsége.

A számítás méterben, a terület UTM zónájába vetítve történik (Veresegyház: EPSG:32634).
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pyproj import Transformer
import shapely
from shapely import make_valid
from shapely.geometry import LineString, Point, mapping, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

# (ts, lat, lon)
TrackPoint = tuple[int, float, float]


def utm_epsg(lat: float, lon: float) -> int:
    zone = int(math.floor((lon + 180) / 6)) + 1
    zone = min(max(zone, 1), 60)
    return (32600 if lat >= 0 else 32700) + zone


@dataclass(frozen=True)
class LocalProjection:
    epsg: int
    _fwd: Transformer
    _inv: Transformer

    @classmethod
    def for_point(cls, lat: float, lon: float) -> LocalProjection:
        epsg = utm_epsg(lat, lon)
        return cls(
            epsg,
            Transformer.from_crs(4326, epsg, always_xy=True),
            Transformer.from_crs(epsg, 4326, always_xy=True),
        )

    def to_m(self, geom: BaseGeometry) -> BaseGeometry:
        return shapely.transform(geom, self._fwd.transform, interleaved=False)

    def to_wgs(self, geom: BaseGeometry) -> BaseGeometry:
        return shapely.transform(geom, self._inv.transform, interleaved=False)

    def xy(self, lat: float, lon: float) -> tuple[float, float]:
        return self._fwd.transform(lon, lat)


def split_track(
    points: Sequence[TrackPoint], proj: LocalProjection, max_gap_m: float
) -> list[list[tuple[float, float]]]:
    """Időrendbe rendezett pontokat szakaszokra bont, ha két pont távolsága > max_gap_m."""
    segs: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    prev: tuple[float, float] | None = None
    for _, lat, lon in sorted(points, key=lambda p: p[0]):
        xy = proj.xy(lat, lon)
        if prev is not None and math.dist(prev, xy) > max_gap_m:
            segs.append(cur)
            cur = []
        cur.append(xy)
        prev = xy
    if cur:
        segs.append(cur)
    return segs


def track_geometries(segments: Iterable[list[tuple[float, float]]]) -> list[BaseGeometry]:
    out: list[BaseGeometry] = []
    for seg in segments:
        if len(seg) >= 2:
            out.append(LineString(seg))
        elif seg:
            out.append(Point(seg[0]))
    return out


def coverage_geometry(
    tracks: Mapping[str, Sequence[TrackPoint]],
    proj: LocalProjection,
    buffer_m: float,
    max_gap_m: float,
    buffer_by_user: Mapping[str, float] | None = None,
) -> BaseGeometry:
    """Az összes nyomvonal pufferének uniója, méteres vetületben (drón-útvonalnak szélesebb sáv adható)."""
    parts: list[BaseGeometry] = []
    for user, pts in tracks.items():
        buf = (buffer_by_user or {}).get(user, buffer_m)
        for g in track_geometries(split_track(pts, proj, max_gap_m)):
            parts.append(g.buffer(buf, quad_segs=6))
    if not parts:
        return Point(0, 0).buffer(0)  # üres poligon
    return unary_union(parts)


def parse_geometry(geojson: str | Mapping[str, Any]) -> BaseGeometry:
    data = json.loads(geojson) if isinstance(geojson, str) else geojson
    if data.get("type") == "Feature":
        data = data["geometry"]
    geom = shape(data)
    if not geom.is_valid:
        geom = make_valid(geom)
    return geom


def sector_coverage_percent(sector_m: BaseGeometry, coverage_m: BaseGeometry) -> float:
    area = sector_m.area
    if area <= 0:
        return 0.0
    covered = sector_m.intersection(coverage_m).area
    return round(min(100.0, covered / area * 100.0), 1)


@dataclass
class CoverageResult:
    geometry_wgs: BaseGeometry
    area_m2: float
    sectors: list[dict[str, Any]]

    def geojson(self) -> dict[str, Any]:
        return {
            "type": "Feature",
            "properties": {"title": "Átvizsgált terület", "area_m2": round(self.area_m2)},
            "geometry": mapping(self.geometry_wgs) if not self.geometry_wgs.is_empty else None,
        }


def compute_coverage(
    tracks: Mapping[str, Sequence[TrackPoint]],
    sectors: Sequence[tuple[int, str, BaseGeometry]],
    *,
    buffer_m: float,
    max_gap_m: float,
    center: tuple[float, float] | None = None,
    buffer_by_user: Mapping[str, float] | None = None,
) -> CoverageResult:
    """Lefedettség és szektoronkénti százalék.

    :param tracks: felhasználó → [(ts, lat, lon)]
    :param sectors: [(id, név, WGS84 geometria)]
    :param center: (lat, lon) a vetület kiválasztásához; alapból az első pont/szektor.
    """
    if center is None:
        first = next((pts[0] for pts in tracks.values() if pts), None)
        if first is not None:
            center = (first[1], first[2])
        elif sectors:
            c = sectors[0][2].centroid
            center = (c.y, c.x)
        else:
            center = (47.65, 19.28)
    proj = LocalProjection.for_point(*center)
    cov_m = coverage_geometry(tracks, proj, buffer_m, max_gap_m, buffer_by_user)
    sector_rows = []
    for sid, name, geom in sectors:
        sm = proj.to_m(geom)
        sector_rows.append(
            {
                "id": sid,
                "name": name,
                "area_m2": round(sm.area),
                "covered_percent": sector_coverage_percent(sm, cov_m),
            }
        )
    simplified = cov_m.simplify(0.5, preserve_topology=True) if not cov_m.is_empty else cov_m
    return CoverageResult(
        geometry_wgs=proj.to_wgs(simplified) if not simplified.is_empty else simplified,
        area_m2=cov_m.area,
        sectors=sector_rows,
    )
