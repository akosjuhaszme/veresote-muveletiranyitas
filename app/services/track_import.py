"""Utólagos nyomvonal-import GPX és FIT fájlból (pl. Garmin óra, Suunto, Strava export).

A beolvasott pontok ugyanúgy mennek az adatbázisba, mint a pollozottak (``source="import"``),
így bekerülnek a nyomvonalakba, a lefedettségbe, a szektor-százalékokba és az exportba.
Csak a bevetés időablakába eső pontok kerülnek be (adatvédelem).
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime

from defusedxml.ElementTree import fromstring as safe_fromstring  # DTD/entitás-támadások ellen

from app.zello.base import ZelloLocation

MAX_FILE_BYTES = 25 * 1024 * 1024
SEMICIRCLE_TO_DEG = 180.0 / 2**31


class TrackImportError(ValueError):
    pass


@dataclass(frozen=True)
class RawPoint:
    ts: int
    lat: float
    lon: float
    ele: float | None = None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_time(text: str | None) -> int | None:
    if not text:
        return None
    t = text.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(t)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp())


def _safe_xml_text(content: bytes, kind: str) -> str:
    """Szövegként dekódol (UTF-8 / BOM szerinti UTF-16) és tiltja a DOCTYPE/ENTITY-t, így a
    kódolással (pl. UTF-16) nem lehet megkerülni az ellenőrzést."""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = content.decode("utf-16", errors="replace")
    else:
        text = content.decode("utf-8-sig", errors="replace")
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise TrackImportError(f"A {kind} nem tartalmazhat DOCTYPE/ENTITY deklarációt.")
    return text


def parse_gpx(content: bytes) -> list[RawPoint]:
    try:
        root = safe_fromstring(_safe_xml_text(content, "GPX"))
    except ET.ParseError as exc:
        raise TrackImportError(f"Hibás GPX: {exc}") from exc
    if _local(root.tag) != "gpx":
        raise TrackImportError("Ez nem GPX fájl.")
    pts: list[RawPoint] = []
    for el in root.iter():
        if _local(el.tag) not in ("trkpt", "rtept"):
            continue
        try:
            lat, lon = float(el.get("lat", "")), float(el.get("lon", ""))
        except ValueError:
            continue
        ts = ele = None
        for child in el:
            name = _local(child.tag)
            if name == "time":
                ts = _parse_time(child.text)
            elif name == "ele":
                try:
                    ele = float(child.text or "")
                except ValueError:
                    ele = None
        if ts is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
            pts.append(RawPoint(ts, lat, lon, ele))
    return pts


def parse_fit(content: bytes) -> list[RawPoint]:
    import fitdecode

    pts: list[RawPoint] = []
    try:
        with fitdecode.FitReader(io.BytesIO(content), check_crc=fitdecode.CrcCheck.WARN) as fit:
            for frame in fit:
                if not isinstance(frame, fitdecode.FitDataMessage) or frame.name != "record":
                    continue
                vals = {f.name: f.value for f in frame.fields}
                lat_sc, lon_sc, ts = vals.get("position_lat"), vals.get("position_long"), vals.get("timestamp")
                if lat_sc is None or lon_sc is None or ts is None:
                    continue
                lat, lon = lat_sc * SEMICIRCLE_TO_DEG, lon_sc * SEMICIRCLE_TO_DEG
                if isinstance(ts, datetime):
                    ts = ts if ts.tzinfo else ts.replace(tzinfo=UTC)
                    ts_i = int(ts.timestamp())
                else:
                    ts_i = int(ts) + 631065600  # FIT epoch: 1989-12-31
                ele = vals.get("enhanced_altitude", vals.get("altitude"))
                if -90 <= lat <= 90 and -180 <= lon <= 180:
                    pts.append(RawPoint(ts_i, lat, lon, float(ele) if isinstance(ele, (int, float)) else None))
    except fitdecode.FitError as exc:
        raise TrackImportError(f"Hibás FIT fájl: {exc}") from exc
    return pts


def _parse_dt(text: str, tz: str | None) -> int | None:
    t = text.strip()
    if not t:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S.%f", "%Y/%m/%d %H:%M:%S",
                "%m/%d/%Y %I:%M:%S.%f %p", "%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S"):
        try:
            dt = datetime.strptime(t, fmt)
            break
        except ValueError:
            continue
    else:
        ts = _parse_time(t)  # ISO 8601
        return ts
    if tz:
        from zoneinfo import ZoneInfo

        dt = dt.replace(tzinfo=ZoneInfo(tz))
    else:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp())


def parse_csv(content: bytes, local_tz: str = "Europe/Budapest") -> list[RawPoint]:
    """Drón repülési napló CSV (pl. Airdata: datetime(utc), latitude, longitude; DJI log viewer:
    OSD.latitude, OSD.longitude, CUSTOM.date/updateTime [local])."""
    import csv

    text = content.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = csv.reader(io.StringIO(text), dialect)
    header = [h.strip().lower() for h in next(rows, [])]

    def col(*cands: str, contains: str | None = None) -> int | None:
        for c in cands:
            if c in header:
                return header.index(c)
        if contains:
            for i, h in enumerate(header):
                if contains in h:
                    return i
        return None

    ilat = col("latitude", "osd.latitude", "lat", contains="latitude")
    ilon = col("longitude", "osd.longitude", "lon", "lng", contains="longitude")
    iutc = col("datetime(utc)", "datetime (utc)", "time(utc)", "timestamp", "datetime")
    idate, itime = col("custom.date [local]"), col("custom.updatetime [local]")
    ialt = col("altitude(m)", "altitude", "osd.altitude [m]", contains="altitude")
    if ilat is None or ilon is None or (iutc is None and (idate is None or itime is None)):
        raise TrackImportError("A CSV-ben nem találom a szélesség/hosszúság/időpont oszlopokat "
                               "(pl. latitude, longitude, datetime(utc)).")
    pts: list[RawPoint] = []
    for r in rows:
        try:
            lat, lon = float(r[ilat]), float(r[ilon])
        except (ValueError, IndexError):
            continue
        if lat == 0 and lon == 0 or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        try:
            if iutc is not None:
                h = header[iutc]
                ts = _parse_dt(r[iutc], None if ("utc" in h or "timestamp" in h) else local_tz)
            else:
                ts = _parse_dt(f"{r[idate]} {r[itime]}", local_tz)  # type: ignore[index]
        except IndexError:
            continue
        if ts is None:
            continue
        ele = None
        if ialt is not None:
            try:
                ele = float(r[ialt])
            except (ValueError, IndexError):
                ele = None
        pts.append(RawPoint(ts, lat, lon, ele))
    return pts


def parse_kml_track(content: bytes) -> list[RawPoint]:
    """KML gx:Track (when + gx:coord) vagy időbélyeges pontok (TimeStamp + Point)."""
    try:
        root = safe_fromstring(_safe_xml_text(content, "KML"))
    except ET.ParseError as exc:
        raise TrackImportError(f"Hibás KML: {exc}") from exc
    pts: list[RawPoint] = []
    for tr in root.iter():
        if _local(tr.tag) != "Track":
            continue
        whens = [_parse_time(e.text) for e in tr if _local(e.tag) == "when"]
        coords = [e.text for e in tr if _local(e.tag) == "coord"]
        for ts, c in zip(whens, coords, strict=False):
            parts = (c or "").split()
            if ts is None or len(parts) < 2:
                continue
            try:
                lon, lat = float(parts[0]), float(parts[1])
                ele = float(parts[2]) if len(parts) > 2 else None
            except ValueError:
                continue
            pts.append(RawPoint(ts, lat, lon, ele))
    if not pts:  # időbélyeges Placemark pontok
        for pm in root.iter():
            if _local(pm.tag) != "Placemark":
                continue
            when = next((e.text for e in pm.iter() if _local(e.tag) == "when"), None)
            coord = next((e.text for e in pm.iter() if _local(e.tag) == "coordinates"), None)
            ts = _parse_time(when)
            parts = (coord or "").strip().split(",")
            if ts is not None and len(parts) >= 2:
                try:
                    pts.append(RawPoint(ts, float(parts[1]), float(parts[0])))
                except ValueError:
                    continue
    if not pts:
        raise TrackImportError("A KML-ben nincs időbélyeges útvonal (gx:Track vagy TimeStamp-es pontok kellenek).")
    return pts


def thin(points: list[RawPoint], min_interval_s: int = 5) -> list[RawPoint]:
    """Időrendbe rendez, kiszűri az azonos időbélyegűeket, és legfeljebb 5 mp-enként tart meg pontot."""
    out: list[RawPoint] = []
    for p in sorted(points, key=lambda p: p.ts):
        if out and p.ts - out[-1].ts < min_interval_s:
            continue
        out.append(p)
    return out


def parse_track_file(filename: str, content: bytes) -> list[RawPoint]:
    if len(content) > MAX_FILE_BYTES:
        raise TrackImportError("A fájl túl nagy (max. 25 MB).")
    name = filename.lower()
    is_fit = name.endswith(".fit") or content[8:12] == b".FIT"
    if is_fit:
        pts = parse_fit(content)
    elif name.endswith(".csv"):
        pts = parse_csv(content)
    elif name.endswith(".kml") or b"<kml" in content[:2048]:
        pts = parse_kml_track(content)
    else:
        pts = parse_gpx(content)
    if not pts:
        raise TrackImportError("A fájlban nincs időbélyeges nyomvonalpont (a GPX-ben kell <time> elem).")
    return thin(pts)


def to_locations(points: list[RawPoint], username: str, display_name: str) -> list[ZelloLocation]:
    return [
        ZelloLocation(username=username, display_name=display_name, latitude=p.lat, longitude=p.lon,
                      last_report=p.ts, altitude=p.ele)
        for p in points
    ]
