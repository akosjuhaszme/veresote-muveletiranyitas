"""what3words integráció (API v3).

Az API-kulcs kizárólag a szerveren van (``W3W_API_KEY``), a frontend a saját backendünkön
keresztül kérdez. Kulcs nélkül a funkció ki van kapcsolva; MOCK_MODE-ban kulcs nélkül egy
determinisztikus, nyilvánvalóan hamis címeket adó szimulátor fut (csak fejlesztéshez).
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

import httpx

from app.config import Settings

log = logging.getLogger(__name__)

# ///szó.szó.szó – bármely nyelv betűivel (számjegy és aláhúzás nélkül)
WORDS_RE = re.compile(r"^(?:/{3})?([^\W\d_]+)[.｡。･・︒។։။۔።।]([^\W\d_]+)[.｡。･・︒។։။۔።।]([^\W\d_]+)$")

W3W_ERROR_MESSAGES: dict[str, str] = {
    "BadWords": "Érvénytelen what3words cím (három szó, ponttal elválasztva, pl. ///alma.körte.szilva).",
    "BadCoordinates": "Érvénytelen koordináta.",
    "BadLanguage": "A megadott nyelv nem támogatott (W3W_LANGUAGE).",
    "BadBoundingBox": "Érvénytelen terület a rácshoz.",
    "BadBoundingBoxTooBig": "Túl nagy terület a rácshoz – nagyíts rá jobban.",
    "InvalidKey": "Érvénytelen what3words API-kulcs (W3W_API_KEY).",
    "MissingKey": "Hiányzó what3words API-kulcs.",
    "SuspendedKey": "A what3words API-kulcs fel van függesztve.",
    "QuotaExceeded": "A what3words csomag ezt a műveletet nem engedi, vagy elfogyott a havi kvóta.",
    "PlanLimitReached": "A what3words díjcsomag ezt a műveletet nem engedi.",
    "RateLimitExceeded": "Túl sok what3words kérés – próbáld újra kicsit később.",
    "MissingWords": "Hiányzó what3words cím.",
    "BadFormat": "Hibás formátum-paraméter.",
    "401": "Hiányzó vagy érvénytelen what3words API-kulcs.",
    "402": "A what3words díjcsomag ezt a műveletet nem engedi, vagy elfogyott a havi kvóta.",
    "429": "Túl sok what3words kérés – próbáld újra kicsit később.",
    "conn": "A what3words szolgáltatás nem érhető el.",
}


class W3WError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(W3W_ERROR_MESSAGES.get(code, f"what3words hiba ({code})"))


def normalize_words(text: str) -> str:
    """'///Alma.Körte.Szilva ' → 'alma.körte.szilva'. Hibás formátumra ``W3WError('BadWords')``."""
    m = WORDS_RE.match(text.strip().lower())
    if not m:
        raise W3WError("BadWords")
    return ".".join(m.groups())


@dataclass
class W3WAddress:
    words: str
    lat: float
    lon: float
    nearest_place: str = ""
    country: str = ""
    language: str = ""
    square: dict[str, float] = field(default_factory=dict)  # south, west, north, east
    map_url: str = ""
    mock: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# legalább „szó.szó.k” – az autosuggest a harmadik szó elejéből is javasol
PARTIAL_RE = re.compile(r"^(?:/{0,3})([^\W\d_]+)[.。･・]([^\W\d_]+)[.。･・]([^\W\d_]+)$")


def normalize_partial(text: str) -> str:
    m = PARTIAL_RE.match(text.strip().lower())
    if not m:
        raise W3WError("BadWords")
    return ".".join(m.groups())


@dataclass
class W3WSuggestion:
    words: str
    nearest_place: str = ""
    country: str = ""
    distance_km: float | None = None
    rank: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class W3WClient(Protocol):
    async def autosuggest(self, text: str, focus: tuple[float, float] | None = None,
                          n: int = 5) -> list[W3WSuggestion]:
        """Félrehallott / hiányos címre a legvalószínűbb javaslatok (a fókuszponthoz közeliek elöl)."""
        ...

    async def to_words(self, lat: float, lon: float) -> W3WAddress: ...

    async def to_coords(self, words: str) -> W3WAddress: ...

    async def grid(self, south: float, west: float, north: float, east: float) -> list[list[list[float]]]:
        """[[[lat1, lon1], [lat2, lon2]], ...] vonalszakaszok."""
        ...

    async def close(self) -> None: ...


def _check_coords(lat: float, lon: float) -> None:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or math.isnan(lat) or math.isnan(lon):
        raise W3WError("BadCoordinates")


def _parse_address(d: dict[str, Any]) -> W3WAddress:
    sq = d.get("square") or {}
    sw, ne = sq.get("southwest") or {}, sq.get("northeast") or {}
    c = d.get("coordinates") or {}
    return W3WAddress(
        words=str(d.get("words", "")),
        lat=float(c.get("lat")),
        lon=float(c.get("lng")),
        nearest_place=str(d.get("nearestPlace") or ""),
        country=str(d.get("country") or ""),
        language=str(d.get("language") or ""),
        square={"south": sw.get("lat"), "west": sw.get("lng"), "north": ne.get("lat"), "east": ne.get("lng")}
        if sw and ne
        else {},
        map_url=str(d.get("map") or ""),
    )


class _LRU:
    def __init__(self, size: int = 2000) -> None:
        self.size = size
        self.data: OrderedDict[Any, W3WAddress] = OrderedDict()

    def get(self, key: Any) -> W3WAddress | None:
        if key in self.data:
            self.data.move_to_end(key)
            return self.data[key]
        return None

    def put(self, key: Any, val: W3WAddress) -> None:
        self.data[key] = val
        self.data.move_to_end(key)
        while len(self.data) > self.size:
            self.data.popitem(last=False)


class HttpW3WClient:
    def __init__(self, api_key: str, *, language: str = "hu", base_url: str = "https://api.what3words.com/v3",
                 timeout: float = 10.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._language = language
        # A kulcs fejlécben megy, nem az URL-ben (így naplóba/proxy-logba sem kerül).
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport,
                                       headers={"X-Api-Key": api_key, "User-Agent": "veresote-muveletiranyitas/1.0"})
        self._cache = _LRU()

    async def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = await self._http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise W3WError("conn", type(exc).__name__) from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise W3WError("conn", f"HTTP {resp.status_code}") from exc
        if isinstance(data, dict) and "error" in data:
            err = data["error"] or {}
            code = str(err.get("code") or "")
            if code not in W3W_ERROR_MESSAGES:
                code = str(resp.status_code)
            raise W3WError(code, str(err.get("message") or ""))
        if resp.status_code >= 400 or not isinstance(data, dict):
            raise W3WError(str(resp.status_code))
        return data

    async def to_words(self, lat: float, lon: float) -> W3WAddress:
        _check_coords(lat, lon)
        key = ("c", round(lat, 6), round(lon, 6))
        if (hit := self._cache.get(key)) is not None:
            return hit
        params = {"coordinates": f"{lat:.6f},{lon:.6f}", "language": self._language, "format": "json"}
        try:
            data = await self._get("/convert-to-3wa", params)
        except W3WError as exc:
            if exc.code != "BadLanguage" or self._language == "en":
                raise
            log.warning("what3words: a(z) %r nyelv nem elérhető ezzel a kulccsal, angolra váltok", self._language)
            self._language = params["language"] = "en"
            data = await self._get("/convert-to-3wa", params)
        addr = _parse_address(data)
        self._cache.put(key, addr)
        self._cache.put(("w", addr.words), addr)
        return addr

    async def to_coords(self, words: str) -> W3WAddress:
        w = normalize_words(words)
        if (hit := self._cache.get(("w", w))) is not None:
            return hit
        addr = _parse_address(await self._get("/convert-to-coordinates", {"words": w, "format": "json"}))
        self._cache.put(("w", w), addr)
        return addr

    async def autosuggest(self, text: str, focus: tuple[float, float] | None = None,
                          n: int = 5) -> list[W3WSuggestion]:
        params: dict[str, Any] = {"input": normalize_partial(text), "n-results": max(1, min(n, 10)),
                                  "language": self._language, "format": "json"}
        if focus is not None:
            _check_coords(*focus)
            params["focus"] = f"{focus[0]:.6f},{focus[1]:.6f}"
        data = await self._get("/autosuggest", params)
        return [W3WSuggestion(words=str(s.get("words", "")), nearest_place=str(s.get("nearestPlace") or ""),
                              country=str(s.get("country") or ""), distance_km=s.get("distanceToFocusKm"),
                              rank=int(s.get("rank") or 0))
                for s in data.get("suggestions") or [] if s.get("words")]

    async def grid(self, south: float, west: float, north: float, east: float) -> list[list[list[float]]]:
        data = await self._get("/grid-section",
                               {"bounding-box": f"{south:.6f},{west:.6f},{north:.6f},{east:.6f}", "format": "json"})
        return [
            [[ln["start"]["lat"], ln["start"]["lng"]], [ln["end"]["lat"], ln["end"]["lng"]]]
            for ln in data.get("lines") or []
        ]

    async def close(self) -> None:
        await self._http.aclose()


# --- Mock (csak fejlesztéshez) -------------------------------------------------

_MOCK_WORDS = (
    "alma körte szilva barack dió mogyoró eper málna meggy cseresznye "
    "erdő mező patak domb völgy forrás tó rét liget ösvény "
    "róka nyúl őz szarvas bagoly harkály sün mókus gólya fecske "
    "kő fa levél ág gyökér moha páfrány bokor tüske kéreg"
).split()
_CELL_DEG = 3.0 / 111_320.0  # kb. 3 m-es szélességi lépés


class MockW3WClient:
    """Determinisztikus, *nem valódi* what3words címek (``mock.`` előtaggal nem élhetünk, mert
    a formátum három szó – ezért a válasz ``mock=True`` jelzést kap, a felület ezt kiírja)."""

    def __init__(self) -> None:
        self._known: dict[str, W3WAddress] = {}

    def _cell(self, lat: float, lon: float) -> tuple[int, int, float]:
        dlon = _CELL_DEG / max(math.cos(math.radians(lat)), 0.01)
        return math.floor(lat / _CELL_DEG), math.floor(lon / dlon), dlon

    async def to_words(self, lat: float, lon: float) -> W3WAddress:
        _check_coords(lat, lon)
        i, j, dlon = self._cell(lat, lon)
        h = hashlib.sha256(f"{i}:{j}".encode()).digest()
        n = len(_MOCK_WORDS)
        words = ".".join(_MOCK_WORDS[b % n] for b in h[:3])
        s, w = i * _CELL_DEG, j * dlon
        addr = W3WAddress(words=words, lat=s + _CELL_DEG / 2, lon=w + dlon / 2, nearest_place="Veresegyház (mock)",
                          country="HU", language="hu",
                          square={"south": s, "west": w, "north": s + _CELL_DEG, "east": w + dlon}, mock=True)
        self._known[words] = addr
        return addr

    async def autosuggest(self, text: str, focus: tuple[float, float] | None = None,
                          n: int = 5) -> list[W3WSuggestion]:
        """Mock: a korábban lekért címek közül a leghasonlóbbak (elírás/félrehallás szimulálása)."""
        import difflib

        q = normalize_partial(text)
        hits = difflib.get_close_matches(q, list(self._known), n=n, cutoff=0.5)
        hits += [w for w in self._known if w.startswith(q) and w not in hits]
        out = []
        for i, w in enumerate(hits[:n], 1):
            a = self._known[w]
            dist = None
            if focus is not None:
                dist = round(math.hypot((a.lat - focus[0]) * 111.32,
                                        (a.lon - focus[1]) * 111.32 * math.cos(math.radians(a.lat))), 1)
            out.append(W3WSuggestion(words=w, nearest_place=a.nearest_place, country=a.country,
                                     distance_km=dist, rank=i))
        return out

    async def to_coords(self, words: str) -> W3WAddress:
        w = normalize_words(words)
        if w not in self._known:
            raise W3WError("BadWords", "mock: csak a korábban lekért címek ismertek")
        return self._known[w]

    async def grid(self, south: float, west: float, north: float, east: float) -> list[list[list[float]]]:
        i0, j0, dlon = self._cell(south, west)
        lines: list[list[list[float]]] = []
        lat = i0 * _CELL_DEG
        while lat <= north and len(lines) < 2000:
            lines.append([[lat, west], [lat, east]])
            lat += _CELL_DEG
        lon = j0 * dlon
        while lon <= east and len(lines) < 4000:
            lines.append([[south, lon], [north, lon]])
            lon += dlon
        return lines

    async def close(self) -> None:
        return None


def create_w3w_client(settings: Settings) -> W3WClient | None:
    key = settings.w3w_api_key.get_secret_value()
    if key:
        log.info("what3words bekapcsolva (nyelv: %s)", settings.w3w_language)
        return HttpW3WClient(key, language=settings.w3w_language, base_url=settings.w3w_base_url)
    if settings.mock_mode:
        log.info("what3words: MOCK (nem valódi címek)")
        return MockW3WClient()
    log.info("what3words kikapcsolva (nincs W3W_API_KEY)")
    return None
