"""Alaptérkép-katalógus: légifotók / műholdképek, országonként bővíthetően.

Beépített rétegek kulccsal kapcsolhatók be (``BASEMAPS=esri_clarity,lechner_2025,…``), saját
réteg az ``EXTRA_BASEMAPS`` JSON-listával adható meg. Minden réteg EPSG:3857-ben (web mercator)
érhető el, ``xyz`` (csempe-sablon) vagy ``wms`` típussal. A csempéket a néző böngészője tölti le.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

CC_BY = '<a href=https://creativecommons.org/licenses/by/4.0/deed.hu target=_blank rel=noopener>CC BY 4.0</a>'

CATALOG: dict[str, dict[str, Any]] = {
    # --- világ / Európa ---
    "esri_clarity": {
        "name": "Légifotó – Esri Clarity (régebbi felvétel, gyakran élesebb)", "region": "világ", "type": "xyz",
        "url": "https://clarity.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "max_native_zoom": 19, "attribution": "Légifotó &copy; Esri, Maxar, Earthstar Geographics",
    },
    "s2cloudless_2024": {
        "name": "Műholdkép – Sentinel-2 2024 (10 m, egész Európa)", "region": "EU", "type": "xyz",
        "url": "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2024_3857/default/g/{z}/{y}/{x}.jpg",
        "max_native_zoom": 15, "sharp_zoom": 14,
        "attribution": "<a href=https://s2maps.eu target=_blank rel=noopener>Sentinel-2 cloudless</a> by EOX IT "
                       "Services GmbH (Contains modified Copernicus Sentinel data 2024), CC BY-NC-SA 4.0",
    },
    # --- Magyarország ---
    "lechner_2025": {
        # az ingyenes (CC BY) szolgáltatás 2,5 m/pixel – közelre elmosódik, a jobb felbontás díjköteles (#10)
        "name": "Ortofotó 2025 (Lechner, 2,5 m – áttekintéshez)", "region": "HU", "type": "wms", "sharp_zoom": 16,
        "url": "https://inspire.lechnerkozpont.hu/geoservices/orthoimagery_2025/service", "layers": "OI_2025",
        "attribution": "&copy; <a href=https://lechnerkozpont.hu target=_blank rel=noopener>Lechner Tudásközpont</a>, "
                       + CC_BY,
    },
    "lechner_2023": {
        "name": "Ortofotó 2023 (Lechner, 2,5 m – áttekintéshez)", "region": "HU", "type": "wms", "sharp_zoom": 16,
        "url": "https://inspire.lechnerkozpont.hu/geoservices/orthoimagery_2023/service", "layers": "OI_2023",
        "attribution": "&copy; <a href=https://lechnerkozpont.hu target=_blank rel=noopener>Lechner Tudásközpont</a>, "
                       + CC_BY,
    },
    # --- szomszédos országok (határ menti kereséshez; a felhasználási feltételeket ellenőrizd) ---
    "at_basemap": {
        "name": "Ausztria – basemap.at ortofotó (30 cm)", "region": "AT", "type": "xyz",
        "url": "https://mapsneu.wien.gv.at/basemap/bmaporthofoto30cm/normal/google3857/{z}/{y}/{x}.jpeg",
        "max_native_zoom": 19,
        "attribution": "&copy; <a href=https://basemap.at target=_blank rel=noopener>basemap.at</a>, " + CC_BY,
    },
    "cz_cuzk": {
        "name": "Csehország – ČÚZK ortofotó", "region": "CZ", "type": "xyz",
        "url": "https://ags.cuzk.gov.cz/arcgis1/rest/services/ORTOFOTO_WM/MapServer/tile/{z}/{y}/{x}",
        "max_native_zoom": 19, "attribution": "&copy; <a href=https://cuzk.gov.cz target=_blank rel=noopener>ČÚZK</a>",
    },
    "hr_dgu": {
        "name": "Horvátország – DGU ortofotó 2022", "region": "HR", "type": "wms",
        "url": "https://geoportal.dgu.hr/services/inspire/orthophoto_2022/wms", "layers": "OI.OrthoimageCoverage",
        "attribution": "&copy; <a href=https://dgu.gov.hr target=_blank rel=noopener>Državna geodetska uprava</a>",
    },
}

DEFAULT_KEYS = "esri_clarity,lechner_2025,s2cloudless_2024"


class BasemapConfigError(ValueError):
    pass


def _validate(layer: dict[str, Any], origin: str) -> dict[str, Any]:
    name, typ, url = layer.get("name"), layer.get("type"), layer.get("url")
    if not name or typ not in ("xyz", "wms") or not isinstance(url, str):
        raise BasemapConfigError(f"Hibás alaptérkép ({origin}): kell name, type (xyz|wms) és url")
    if not url.startswith("https://") or not urlsplit(url).hostname:
        raise BasemapConfigError(f"Az alaptérkép URL-je csak https:// lehet ({name})")
    if typ == "wms" and not layer.get("layers"):
        raise BasemapConfigError(f"WMS alaptérképhez kell a layers mező ({name})")
    out = {"name": str(name)[:100], "type": typ, "url": url, "attribution": str(layer.get("attribution") or ""),
           "region": str(layer.get("region") or "")}
    if layer.get("sharp_zoom"):  # e fölött a nagyítás fölött a kép már elmosódott (felbontás)
        out["sharp_zoom"] = int(layer["sharp_zoom"])
    if typ == "wms":
        out["layers"] = str(layer["layers"])
    else:
        out["max_native_zoom"] = int(layer.get("max_native_zoom") or 19)
    return out


def resolve_basemaps(keys: str, extra_json: str = "", legacy_wms: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """A bekapcsolt alaptérképek listája (beépített kulcsok + saját JSON + régi ORTHO_WMS_* beállítás)."""
    out: list[dict[str, Any]] = []
    for key in [k.strip() for k in (keys or "").split(",") if k.strip()]:
        if key not in CATALOG:
            raise BasemapConfigError(f"Ismeretlen alaptérkép-kulcs: {key} (ismert: {', '.join(CATALOG)})")
        out.append({"key": key, **_validate(CATALOG[key], key)})
    if extra_json.strip():
        try:
            extra = json.loads(extra_json)
        except json.JSONDecodeError as exc:
            raise BasemapConfigError(f"Az EXTRA_BASEMAPS nem érvényes JSON: {exc}") from exc
        if not isinstance(extra, list):
            raise BasemapConfigError("Az EXTRA_BASEMAPS JSON-lista legyen")
        for i, layer in enumerate(extra):
            out.append({"key": f"extra{i}", **_validate(layer, f"EXTRA_BASEMAPS[{i}]")})
    if legacy_wms and legacy_wms.get("url") and legacy_wms.get("layers"):
        if not any(b["url"] == legacy_wms["url"] and b.get("layers") == legacy_wms["layers"] for b in out):
            out.append({"key": "ortho_wms", **_validate({**legacy_wms, "type": "wms"}, "ORTHO_WMS_*")})
    return out


def csp_hosts(basemaps: list[dict[str, Any]]) -> list[str]:
    return sorted({f"https://{urlsplit(b['url']).netloc}" for b in basemaps})


def catalog_overview() -> list[dict[str, str]]:
    return [{"key": k, "name": v["name"], "region": v["region"]} for k, v in CATALOG.items()]
