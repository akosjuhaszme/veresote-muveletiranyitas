"""Export GPX, KML és GeoJSON formátumba (CalTopo-importra alkalmas)."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from shapely.geometry import LineString, MultiPolygon, Polygon, mapping
from shapely.geometry.base import BaseGeometry

from app.services.coverage import LocalProjection, TrackPoint, split_track

GPX_NS = "http://www.topografix.com/GPX/1/1"
KML_NS = "http://www.opengis.net/kml/2.2"


@dataclass
class ExportTrack:
    username: str
    display_name: str
    color: str
    team: str | None
    points: Sequence[TrackPoint]


@dataclass
class ExportSector:
    name: str
    color: str
    team: str | None
    geometry: BaseGeometry  # WGS84
    covered_percent: float | None = None


@dataclass
class ExportPoi:
    name: str
    kind_label: str
    color: str
    lat: float
    lon: float
    note: str | None = None


@dataclass
class ExportData:
    mission_name: str
    started_at: int
    ended_at: int | None
    tracks: list[ExportTrack]
    sectors: list[ExportSector]
    coverage: BaseGeometry | None  # WGS84
    buffer_m: float
    max_gap_m: float
    pois: list[ExportPoi] = field(default_factory=list)


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _segments_wgs(t: ExportTrack, max_gap_m: float) -> list[list[TrackPoint]]:
    """Szakaszokra bontás (lat/lon + időbélyeg megtartásával)."""
    pts = sorted(t.points, key=lambda p: p[0])
    if not pts:
        return []
    proj = LocalProjection.for_point(pts[0][1], pts[0][2])
    seg_lengths = [len(s) for s in split_track(pts, proj, max_gap_m)]
    out, i = [], 0
    for n in seg_lengths:
        out.append(list(pts[i : i + n]))
        i += n
    return out


def _polygons(geom: BaseGeometry | None) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    if hasattr(geom, "geoms"):
        return [g for sub in geom.geoms for g in _polygons(sub)]
    return []


def _fmt(v: float) -> str:
    return f"{v:.7f}".rstrip("0").rstrip(".")


# --- GPX ---------------------------------------------------------------------


def to_gpx(data: ExportData) -> str:
    ET.register_namespace("", GPX_NS)
    gpx = ET.Element(f"{{{GPX_NS}}}gpx", {"version": "1.1", "creator": "VeresÖTE Műveletirányítás"})
    meta = ET.SubElement(gpx, f"{{{GPX_NS}}}metadata")
    ET.SubElement(meta, f"{{{GPX_NS}}}name").text = data.mission_name
    ET.SubElement(meta, f"{{{GPX_NS}}}time").text = _iso(data.started_at)

    for p in data.pois:
        wpt = ET.SubElement(gpx, f"{{{GPX_NS}}}wpt", {"lat": _fmt(p.lat), "lon": _fmt(p.lon)})
        ET.SubElement(wpt, f"{{{GPX_NS}}}name").text = p.name
        ET.SubElement(wpt, f"{{{GPX_NS}}}desc").text = p.kind_label + (f" – {p.note}" if p.note else "")
        ET.SubElement(wpt, f"{{{GPX_NS}}}type").text = p.kind_label

    for t in data.tracks:
        segs = _segments_wgs(t, data.max_gap_m)
        if not segs:
            continue
        trk = ET.SubElement(gpx, f"{{{GPX_NS}}}trk")
        ET.SubElement(trk, f"{{{GPX_NS}}}name").text = t.display_name
        ET.SubElement(trk, f"{{{GPX_NS}}}desc").text = (
            f"Zello: {t.username}" + (f" · Csapat: {t.team}" if t.team else "")
        )
        ET.SubElement(trk, f"{{{GPX_NS}}}type").text = "Nyomvonal"
        for seg in segs:
            trkseg = ET.SubElement(trk, f"{{{GPX_NS}}}trkseg")
            for ts, lat, lon in seg:
                pt = ET.SubElement(trkseg, f"{{{GPX_NS}}}trkpt", {"lat": _fmt(lat), "lon": _fmt(lon)})
                ET.SubElement(pt, f"{{{GPX_NS}}}time").text = _iso(ts)

    # Szektorhatárok zárt vonalként (a GPX nem ismer poligont)
    for s in data.sectors:
        for poly in _polygons(s.geometry):
            trk = ET.SubElement(gpx, f"{{{GPX_NS}}}trk")
            ET.SubElement(trk, f"{{{GPX_NS}}}name").text = f"Szektor: {s.name}"
            ET.SubElement(trk, f"{{{GPX_NS}}}type").text = "Szektor"
            trkseg = ET.SubElement(trk, f"{{{GPX_NS}}}trkseg")
            for lon, lat in poly.exterior.coords:
                ET.SubElement(trkseg, f"{{{GPX_NS}}}trkpt", {"lat": _fmt(lat), "lon": _fmt(lon)})

    ET.indent(gpx)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(gpx, encoding="unicode")


# --- KML ---------------------------------------------------------------------


def kml_color(hex_color: str, alpha: int = 255) -> str:
    """#rrggbb → aabbggrr (KML)."""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        h = "3388ff"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"{alpha:02x}{b}{g}{r}".lower()


def _kml_coords(coords: Sequence[tuple[float, ...]]) -> str:
    return " ".join(f"{_fmt(c[0])},{_fmt(c[1])},0" for c in coords)


def _kml_polygon(parent: ET.Element, poly: Polygon) -> None:
    p = ET.SubElement(parent, f"{{{KML_NS}}}Polygon")
    ob = ET.SubElement(ET.SubElement(p, f"{{{KML_NS}}}outerBoundaryIs"), f"{{{KML_NS}}}LinearRing")
    ET.SubElement(ob, f"{{{KML_NS}}}coordinates").text = _kml_coords(poly.exterior.coords)
    for ring in poly.interiors:
        ib = ET.SubElement(ET.SubElement(p, f"{{{KML_NS}}}innerBoundaryIs"), f"{{{KML_NS}}}LinearRing")
        ET.SubElement(ib, f"{{{KML_NS}}}coordinates").text = _kml_coords(ring.coords)


def _kml_style(doc: ET.Element, sid: str, color: str, width: float, fill_alpha: int | None) -> None:
    st = ET.SubElement(doc, f"{{{KML_NS}}}Style", {"id": sid})
    ls = ET.SubElement(st, f"{{{KML_NS}}}LineStyle")
    ET.SubElement(ls, f"{{{KML_NS}}}color").text = kml_color(color)
    ET.SubElement(ls, f"{{{KML_NS}}}width").text = str(width)
    ps = ET.SubElement(st, f"{{{KML_NS}}}PolyStyle")
    ET.SubElement(ps, f"{{{KML_NS}}}color").text = kml_color(color, fill_alpha or 0)
    ET.SubElement(ps, f"{{{KML_NS}}}fill").text = "1" if fill_alpha else "0"


def to_kml(data: ExportData) -> str:
    ET.register_namespace("", KML_NS)
    kml = ET.Element(f"{{{KML_NS}}}kml")
    doc = ET.SubElement(kml, f"{{{KML_NS}}}Document")
    ET.SubElement(doc, f"{{{KML_NS}}}name").text = data.mission_name
    ET.SubElement(doc, f"{{{KML_NS}}}description").text = (
        f"Kezdés: {_iso(data.started_at)}"
        + (f" · Zárás: {_iso(data.ended_at)}" if data.ended_at else "")
        + f" · Puffer: {data.buffer_m:g} m"
    )

    for i, t in enumerate(data.tracks):
        _kml_style(doc, f"trk{i}", t.color, 3, None)
    for i, s in enumerate(data.sectors):
        _kml_style(doc, f"sec{i}", s.color, 2, 0x33)
    _kml_style(doc, "cov", "#00a050", 1, 0x55)
    for i, p in enumerate(data.pois):
        st = ET.SubElement(doc, f"{{{KML_NS}}}Style", {"id": f"poi{i}"})
        ic = ET.SubElement(st, f"{{{KML_NS}}}IconStyle")
        ET.SubElement(ic, f"{{{KML_NS}}}color").text = kml_color(p.color)

    if data.pois:
        f_poi = ET.SubElement(doc, f"{{{KML_NS}}}Folder")
        ET.SubElement(f_poi, f"{{{KML_NS}}}name").text = "Pontok"
        for i, p in enumerate(data.pois):
            pm = ET.SubElement(f_poi, f"{{{KML_NS}}}Placemark")
            ET.SubElement(pm, f"{{{KML_NS}}}name").text = p.name
            ET.SubElement(pm, f"{{{KML_NS}}}description").text = p.kind_label + (f" – {p.note}" if p.note else "")
            ET.SubElement(pm, f"{{{KML_NS}}}styleUrl").text = f"#poi{i}"
            pt = ET.SubElement(pm, f"{{{KML_NS}}}Point")
            ET.SubElement(pt, f"{{{KML_NS}}}coordinates").text = f"{_fmt(p.lon)},{_fmt(p.lat)},0"

    f_trk = ET.SubElement(doc, f"{{{KML_NS}}}Folder")
    ET.SubElement(f_trk, f"{{{KML_NS}}}name").text = "Nyomvonalak"
    for i, t in enumerate(data.tracks):
        segs = [s for s in _segments_wgs(t, data.max_gap_m) if len(s) >= 2]
        if not segs:
            continue
        pm = ET.SubElement(f_trk, f"{{{KML_NS}}}Placemark")
        ET.SubElement(pm, f"{{{KML_NS}}}name").text = t.display_name
        ET.SubElement(pm, f"{{{KML_NS}}}description").text = f"Zello: {t.username}" + (
            f" · Csapat: {t.team}" if t.team else ""
        )
        ET.SubElement(pm, f"{{{KML_NS}}}styleUrl").text = f"#trk{i}"
        mg = ET.SubElement(pm, f"{{{KML_NS}}}MultiGeometry")
        for seg in segs:
            ls = ET.SubElement(mg, f"{{{KML_NS}}}LineString")
            ET.SubElement(ls, f"{{{KML_NS}}}tessellate").text = "1"
            ET.SubElement(ls, f"{{{KML_NS}}}coordinates").text = _kml_coords([(lon, lat) for _, lat, lon in seg])

    f_sec = ET.SubElement(doc, f"{{{KML_NS}}}Folder")
    ET.SubElement(f_sec, f"{{{KML_NS}}}name").text = "Szektorok"
    for i, s in enumerate(data.sectors):
        pm = ET.SubElement(f_sec, f"{{{KML_NS}}}Placemark")
        ET.SubElement(pm, f"{{{KML_NS}}}name").text = s.name
        desc = []
        if s.team:
            desc.append(f"Csapat: {s.team}")
        if s.covered_percent is not None:
            desc.append(f"Lefedettség: {s.covered_percent:g}%")
        ET.SubElement(pm, f"{{{KML_NS}}}description").text = " · ".join(desc)
        ET.SubElement(pm, f"{{{KML_NS}}}styleUrl").text = f"#sec{i}"
        polys = _polygons(s.geometry)
        parent = ET.SubElement(pm, f"{{{KML_NS}}}MultiGeometry") if len(polys) > 1 else pm
        for poly in polys:
            _kml_polygon(parent, poly)

    polys = _polygons(data.coverage)
    if polys:
        f_cov = ET.SubElement(doc, f"{{{KML_NS}}}Folder")
        ET.SubElement(f_cov, f"{{{KML_NS}}}name").text = "Lefedettség"
        pm = ET.SubElement(f_cov, f"{{{KML_NS}}}Placemark")
        ET.SubElement(pm, f"{{{KML_NS}}}name").text = f"Átvizsgált terület ({data.buffer_m:g} m puffer)"
        ET.SubElement(pm, f"{{{KML_NS}}}styleUrl").text = "#cov"
        mg = ET.SubElement(pm, f"{{{KML_NS}}}MultiGeometry")
        for poly in polys:
            _kml_polygon(mg, poly)

    ET.indent(kml)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(kml, encoding="unicode")


# --- GeoJSON -----------------------------------------------------------------


def to_geojson(data: ExportData) -> str:
    feats: list[dict[str, Any]] = []
    for t in data.tracks:
        segs = [s for s in _segments_wgs(t, data.max_gap_m) if len(s) >= 2]
        if not segs:
            continue
        lines = [LineString([(lon, lat) for _, lat, lon in seg]) for seg in segs]
        geom = (
            mapping(lines[0])
            if len(lines) == 1
            else {"type": "MultiLineString", "coordinates": [list(map(list, ln.coords)) for ln in lines]}
        )
        feats.append(
            {
                "type": "Feature",
                "geometry": geom,
                "properties": {
                    "title": t.display_name,
                    "description": f"Zello: {t.username}" + (f" · Csapat: {t.team}" if t.team else ""),
                    "class": "Shape",
                    "kind": "track",
                    "username": t.username,
                    "team": t.team,
                    "start": _iso(segs[0][0][0]),
                    "end": _iso(segs[-1][-1][0]),
                    "times": [[_iso(p[0]) for p in seg] for seg in segs],
                    "stroke": t.color,
                    "stroke-width": 3,
                    "stroke-opacity": 1,
                },
            }
        )
    for s in data.sectors:
        feats.append(
            {
                "type": "Feature",
                "geometry": mapping(s.geometry),
                "properties": {
                    "title": s.name,
                    "description": (f"Csapat: {s.team}" if s.team else "")
                    + (f" · Lefedettség: {s.covered_percent:g}%" if s.covered_percent is not None else ""),
                    "class": "Shape",
                    "kind": "sector",
                    "team": s.team,
                    "covered_percent": s.covered_percent,
                    "stroke": s.color,
                    "stroke-width": 2,
                    "fill": s.color,
                    "fill-opacity": 0.1,
                },
            }
        )
    if data.coverage is not None and not data.coverage.is_empty:
        feats.append(
            {
                "type": "Feature",
                "geometry": mapping(data.coverage),
                "properties": {
                    "title": f"Átvizsgált terület ({data.buffer_m:g} m puffer)",
                    "class": "Shape",
                    "kind": "coverage",
                    "stroke": "#00a050",
                    "stroke-width": 1,
                    "fill": "#00a050",
                    "fill-opacity": 0.3,
                },
            }
        )
    for p in data.pois:
        feats.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [p.lon, p.lat]},
                "properties": {
                    "title": p.name,
                    "description": p.kind_label + (f" – {p.note}" if p.note else ""),
                    "class": "Marker",
                    "kind": "poi",
                    "poi_type": p.kind_label,
                    "marker-color": p.color,
                    "marker-size": "medium",
                },
            }
        )
    return json.dumps(
        {
            "type": "FeatureCollection",
            "properties": {"name": data.mission_name, "start": _iso(data.started_at),
                           "end": _iso(data.ended_at) if data.ended_at else None},
            "features": feats,
        },
        ensure_ascii=False,
    )
