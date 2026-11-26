"""Export formátumok: GPX, KML, GeoJSON."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET

from shapely.geometry import box

from app.services.export import ExportData, ExportSector, ExportTrack, kml_color, to_geojson, to_gpx, to_kml

T0 = 1_700_000_000
GPX = "{http://www.topografix.com/GPX/1/1}"
KML = "{http://www.opengis.net/kml/2.2}"


def data() -> ExportData:
    pts_a = [(T0 + i * 30, 47.65 + i * 1e-4, 19.28) for i in range(10)]
    # nagy ugrás → két szakasz
    pts_b = [(T0, 47.66, 19.29), (T0 + 30, 47.6601, 19.29), (T0 + 60, 47.68, 19.29), (T0 + 90, 47.6801, 19.29)]
    sec = box(19.279, 47.649, 19.282, 47.652)
    return ExportData(
        mission_name="Teszt bevetés – Őrbottyán",
        started_at=T0,
        ended_at=T0 + 3600,
        tracks=[
            ExportTrack("anna", "Kereső 2", "#e6194b", "Alfa", pts_a),
            ExportTrack("bela", "Kiss Béla", "#3cb44b", None, pts_b),
        ],
        sectors=[ExportSector("A1 & <B>", "#4363d8", "Alfa", sec, 42.5)],
        coverage=sec.buffer(0.0001),
        buffer_m=15,
        max_gap_m=300,
    )


def test_gpx_structure() -> None:
    root = ET.fromstring(to_gpx(data()).encode())
    assert root.tag == f"{GPX}gpx" and root.get("version") == "1.1"
    trks = root.findall(f"{GPX}trk")
    names = [t.findtext(f"{GPX}name") for t in trks]
    assert names == ["Kereső 2", "Kiss Béla", "Szektor: A1 & <B>"]
    anna = trks[0].findall(f"{GPX}trkseg/{GPX}trkpt")
    assert len(anna) == 10
    assert anna[0].get("lat") == "47.65" and anna[0].findtext(f"{GPX}time") == "2023-11-14T22:13:20Z"
    assert len(trks[1].findall(f"{GPX}trkseg")) == 2  # szakadás a nyomvonalban


def test_kml_structure() -> None:
    root = ET.fromstring(to_kml(data()).encode())
    doc = root.find(f"{KML}Document")
    folders = {f.findtext(f"{KML}name"): f for f in doc.findall(f"{KML}Folder")}
    assert set(folders) == {"Nyomvonalak", "Szektorok", "Lefedettség"}
    pms = folders["Nyomvonalak"].findall(f"{KML}Placemark")
    assert [p.findtext(f"{KML}name") for p in pms] == ["Kereső 2", "Kiss Béla"]
    coords = pms[0].find(f".//{KML}LineString/{KML}coordinates").text.split()
    assert coords[0] == "19.28,47.65,0"
    assert len(pms[1].findall(f".//{KML}LineString")) == 2
    sec = folders["Szektorok"].find(f"{KML}Placemark")
    assert sec.findtext(f"{KML}name") == "A1 & <B>" and "42.5%" in sec.findtext(f"{KML}description")
    assert sec.find(f".//{KML}Polygon/{KML}outerBoundaryIs") is not None
    assert folders["Lefedettség"].find(f".//{KML}Polygon") is not None


def test_kml_color_conversion() -> None:
    assert kml_color("#e6194b") == "ff4b19e6"
    assert kml_color("#00a050", 0x55) == "5550a000"


def test_geojson_caltopo_style() -> None:
    fc = json.loads(to_geojson(data()))
    assert fc["type"] == "FeatureCollection"
    kinds = [f["properties"]["kind"] for f in fc["features"]]
    assert kinds == ["track", "track", "sector", "coverage"]
    anna = fc["features"][0]
    assert anna["geometry"]["type"] == "LineString"
    assert anna["geometry"]["coordinates"][0] == [19.28, 47.65]
    assert anna["properties"]["title"] == "Kereső 2" and anna["properties"]["stroke"] == "#e6194b"
    assert fc["features"][1]["geometry"]["type"] == "MultiLineString"
    assert fc["features"][2]["geometry"]["type"] == "Polygon"
    assert fc["features"][2]["properties"]["covered_percent"] == 42.5
    for f in fc["features"]:
        assert "title" in f["properties"] and f["properties"]["class"] == "Shape"
