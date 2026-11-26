"""Szektorok importálása GeoJSON vagy KML fájlból."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from typing import Any

import shapely
from defusedxml.ElementTree import fromstring as safe_fromstring  # DTD/entitás-támadások ellen
from shapely.geometry import MultiPolygon, Polygon, mapping, shape

from app.services.coverage import parse_geometry

MAX_VERTICES = 20_000  # szektoronként – a lefedettség-számítás ne akadjon meg


class SectorImportError(ValueError):
    pass


def _poly_features_from_geojson(data: dict[str, Any]) -> list[tuple[str | None, dict[str, Any]]]:
    if data.get("type") == "FeatureCollection":
        feats = data.get("features") or []
    elif data.get("type") == "Feature":
        feats = [data]
    else:
        feats = [{"type": "Feature", "properties": {}, "geometry": data}]
    out = []
    for f in feats:
        geom = (f or {}).get("geometry")
        if not geom or geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        props = f.get("properties") or {}
        name = props.get("name") or props.get("title") or props.get("Name")
        out.append((str(name) if name else None, geom))
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_kml_coords(text: str) -> list[tuple[float, float]]:
    pts = []
    for tok in (text or "").split():
        parts = tok.split(",")
        if len(parts) >= 2:
            pts.append((float(parts[0]), float(parts[1])))
    return pts


def _poly_features_from_kml(text: str) -> list[tuple[str | None, dict[str, Any]]]:
    if "<!ENTITY" in text or "<!DOCTYPE" in text:
        raise SectorImportError("A KML nem tartalmazhat DOCTYPE/ENTITY deklarációt")
    try:
        root = safe_fromstring(text)
    except ET.ParseError as exc:
        raise SectorImportError(f"Hibás KML: {exc}") from exc
    out = []
    for pm in root.iter():
        if _local(pm.tag) != "Placemark":
            continue
        name = next((c.text for c in pm if _local(c.tag) == "name"), None)
        polys = []
        for poly_el in pm.iter():
            if _local(poly_el.tag) != "Polygon":
                continue
            outer: list[tuple[float, float]] = []
            inners: list[list[tuple[float, float]]] = []
            for b in poly_el:
                coords_el = next((e for e in b.iter() if _local(e.tag) == "coordinates"), None)
                if coords_el is None:
                    continue
                ring = _parse_kml_coords(coords_el.text or "")
                if _local(b.tag) == "outerBoundaryIs":
                    outer = ring
                elif _local(b.tag) == "innerBoundaryIs":
                    inners.append(ring)
            if len(outer) >= 3:
                polys.append(Polygon(outer, inners))
        if polys:
            geom = polys[0] if len(polys) == 1 else MultiPolygon(polys)
            out.append((name, mapping(geom)))
    return out


def parse_sector_file(filename: str, content: bytes) -> list[tuple[str, dict[str, Any]]]:
    """Visszaadja a [(név, GeoJSON geometria)] listát. Csak (Multi)Polygon kerül be."""
    text = content.decode("utf-8-sig", errors="replace")
    lower = filename.lower()
    if lower.endswith(".kml") or text.lstrip().startswith("<"):
        raw = _poly_features_from_kml(text)
    else:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SectorImportError(f"Hibás GeoJSON: {exc}") from exc
        raw = _poly_features_from_geojson(data)
    if not raw:
        raise SectorImportError("A fájlban nem található poligon (szektor).")
    out = []
    for i, (name, geom) in enumerate(raw, start=1):
        g = parse_geometry(geom)
        if g.is_empty or g.geom_type not in ("Polygon", "MultiPolygon"):
            try:
                g = shape(geom).buffer(0)
            except Exception as exc:  # noqa: BLE001
                raise SectorImportError(f"Érvénytelen poligon: {name or i}") from exc
        if shapely.get_num_coordinates(g) > MAX_VERTICES:
            raise SectorImportError(f"Túl részletes szektor (max. {MAX_VERTICES} töréspont): {name or i}")
        out.append((name or f"Szektor {i}", mapping(g)))
    return out
