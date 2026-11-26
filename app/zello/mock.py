"""Mock Zello kliens: keresők mozgásának szimulációja Veresegyház környékén.

Minden kereső egy saját téglalap alakú „szektort” jár be fésűs (oda-vissza) mintában,
sétatempóban, enyhe GPS-zajjal. A kliens a valós Zello API-val azonos JSON-t állít elő,
és ugyanazokkal a parserekkel dolgozza fel, mint a valós kliens.

Szándékos „hibák” a riasztások teszteléséhez:
  * az egyik kereső akkuja 20% alá merül,
  * egy másik időnként 8 percre elnémul (nem jelent),
  * egy harmadik kilép a kijelölt szektorából,
  * a jelentések kb. 5%-a rossz pontosságú (> 50 m).
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.zello.base import (
    ZelloHistoryMessage,
    ZelloLocation,
    ZelloUser,
    parse_history,
    parse_history_messages,
    parse_locations,
    parse_users,
)

RADIO_PHRASES = [
    "Itt {cs}, a szektor északi részén haladunk, eddig semmi.",
    "{cs} jelentkezik, elértük a patakot, átkelünk.",
    "Központ, itt {cs}. Lábnyomokat találtunk a sárban, kérjük a kutyást.",
    "{cs}: rossz a térerő, ha nem jelentkezünk, a gerincen vagyunk.",
    "Itt {cs}, a sűrű bozótos részt átvizsgáltuk, továbbmegyünk kelet felé.",
    "{cs} vagyok, vettem, indulunk a megadott pontra.",
    "Központ, {cs}: pihenőt tartunk tíz percet a melegedőnél.",
    "{cs}: megérkeztünk a célponthoz, körbenézünk.",
]
MOCK_MSG_INTERVAL = 150

M_PER_DEG_LAT = 111_320.0

NAMES = [
    ("kovacs.peter", "Kereső 1"),
    ("nagy.anna", "Kereső 2"),
    ("szabo.gabor", "Kereső 3"),
    ("toth.eszter", "Kereső 4"),
    ("horvath.bence", "Kereső 5"),
    ("varga.zsofia", "Kereső 6"),
    ("kiss.mate", "Kereső 7"),
    ("molnar.reka", "Kereső 8"),
    ("balogh.lilla", "Kereső 9"),
    ("papp.levente", "Kereső 10"),
    ("farkas.adam", "Kereső 11"),
    ("takacs.dora", "Kereső 12"),
]

SECTOR_W = 320.0  # m
SECTOR_H = 320.0  # m
LANE_SPACING = 30.0  # m


@dataclass
class _Searcher:
    idx: int
    username: str
    display_name: str
    box: tuple[float, float, float, float]  # x0, y0, x1, y1 (m, a középponthoz képest)
    path: list[tuple[float, float]]
    cum: list[float]
    speed_ms: float
    report_interval: int
    phase: int
    battery_start: float
    battery_drain_per_h: float
    silent: bool = False
    wanderer: bool = False


def _lawnmower(x0: float, y0: float, x1: float, y1: float, spacing: float) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    y, left = y0, True
    while y <= y1 + 1e-6:
        pts += [(x0, y), (x1, y)] if left else [(x1, y), (x0, y)]
        left = not left
        y += spacing
    return pts


class MockZelloClient:
    def __init__(
        self,
        *,
        n_searchers: int = 8,
        center: tuple[float, float] = (47.65, 19.28),
        speed_factor: float = 1.0,
        clock: Callable[[], float] = time.time,
        seed: int = 42,
    ) -> None:
        self.center_lat, self.center_lon = center
        self._clock = clock
        self._speed_factor = speed_factor
        self._t0 = clock()
        self._seed = seed
        rng = random.Random(seed)
        n = max(1, min(n_searchers, len(NAMES)))
        cols = 4
        rows = math.ceil(n / cols)
        gx0 = -cols * SECTOR_W / 2
        gy0 = -rows * SECTOR_H / 2
        self._searchers: list[_Searcher] = []
        self._targets: dict[str, tuple[float, float, float]] = {}
        for i in range(n):
            c, r = i % cols, i // cols
            box = (gx0 + c * SECTOR_W, gy0 + r * SECTOR_H, gx0 + (c + 1) * SECTOR_W, gy0 + (r + 1) * SECTOR_H)
            wanderer = i == 2
            walk = box
            if wanderer:  # a szektor határán túl is jár
                walk = (box[0], box[1], box[2] + 90.0, box[3])
            inset = 10.0
            path = _lawnmower(walk[0] + inset, walk[1] + inset, walk[2] - inset, walk[3] - inset, LANE_SPACING)
            path = path + path[-2::-1]  # oda-vissza, hogy körbeérjen
            cum = [0.0]
            for (ax, ay), (bx, by) in zip(path, path[1:], strict=False):
                cum.append(cum[-1] + math.hypot(bx - ax, by - ay))
            user, name = NAMES[i]
            self._searchers.append(
                _Searcher(
                    idx=i,
                    username=user,
                    display_name=name,
                    box=box,
                    path=path,
                    cum=cum,
                    speed_ms=rng.uniform(0.9, 1.4),  # sétatempó, terepen
                    report_interval=rng.choice([20, 25, 30, 40]),
                    phase=rng.randrange(0, 20),
                    battery_start=23.0 if i == 4 else rng.uniform(55, 100),
                    battery_drain_per_h=rng.uniform(4, 9),
                    silent=i == 5,
                )
            )

    # --- szimuláció ----------------------------------------------------------

    def _sim_now(self) -> float:
        return self._clock()

    def _to_latlon(self, x: float, y: float) -> tuple[float, float]:
        lat = self.center_lat + y / M_PER_DEG_LAT
        lon = self.center_lon + x / (M_PER_DEG_LAT * math.cos(math.radians(self.center_lat)))
        return lat, lon

    def _position_at(self, s: _Searcher, t: float) -> tuple[float, float, float, float]:
        """(x, y, heading_deg, speed_ms) a t időpontban."""
        # a gyorsítás a megtett utat növeli, az időbélyegek valósak maradnak
        elapsed = max(0.0, t - self._t0) * self._speed_factor
        d = (elapsed * s.speed_ms) % s.cum[-1]
        j = 1
        while j < len(s.cum) - 1 and s.cum[j] < d:
            j += 1
        (ax, ay), (bx, by) = s.path[j - 1], s.path[j]
        seg = s.cum[j] - s.cum[j - 1] or 1.0
        f = (d - s.cum[j - 1]) / seg
        heading = (math.degrees(math.atan2(bx - ax, by - ay)) + 360) % 360
        return ax + (bx - ax) * f, ay + (by - ay) * f, heading, s.speed_ms

    def _steered_position(self, s: _Searcher, t: float) -> tuple[float, float, float, float]:
        tgt = self._targets.get(s.username)
        if tgt is None or t < tgt[2]:
            return self._position_at(s, t)
        lat, lon, start = tgt
        x0, y0, _, v = self._position_at(s, start)
        tx = (lon - self.center_lon) * M_PER_DEG_LAT * math.cos(math.radians(self.center_lat))
        ty = (lat - self.center_lat) * M_PER_DEG_LAT
        dist = math.hypot(tx - x0, ty - y0)
        heading = (math.degrees(math.atan2(tx - x0, ty - y0)) + 360) % 360
        walked = (t - start) * v * self._speed_factor
        if dist < 1 or walked >= dist:
            return tx, ty, heading, 0.0
        f = walked / dist
        return x0 + (tx - x0) * f, y0 + (ty - y0) * f, heading, v

    def _is_silent(self, s: _Searcher, t: float) -> bool:
        if not s.silent:
            return False
        minute = ((t - self._t0) / 60.0) % 30.0
        return 10.0 <= minute < 18.0

    def _report_times(self, s: _Searcher, start: float, end: float) -> list[int]:
        base = int(self._t0) + s.phase
        k0 = max(0, math.ceil((start - base) / s.report_interval))
        out: list[int] = []
        t = base + k0 * s.report_interval
        while t <= end:
            if not self._is_silent(s, t):
                out.append(int(t))
            t += s.report_interval
        return out

    def _last_report(self, s: _Searcher, now: float) -> int | None:
        base = int(self._t0) + s.phase
        if now < base:
            return None
        t = base + int((now - base) // s.report_interval) * s.report_interval
        while t >= base:
            if not self._is_silent(s, t):
                return int(t)
            t -= s.report_interval
        return None

    def _raw_report(self, s: _Searcher, ts: int, now: float) -> dict[str, Any]:
        rng = random.Random(f"{self._seed}:{s.idx}:{ts}")
        x, y, heading, speed_ms = self._steered_position(s, ts)
        bad = rng.random() < 0.05
        accuracy = rng.uniform(60, 150) if bad else rng.uniform(3, 15)
        noise = accuracy / 2 if bad else rng.uniform(1, 5)
        x += rng.gauss(0, noise)
        y += rng.gauss(0, noise)
        lat, lon = self._to_latlon(x, y)
        hours = max(0.0, (ts - self._t0) * self._speed_factor / 3600.0)
        battery = max(1, int(round(s.battery_start - s.battery_drain_per_h * hours)))
        return {
            "username": s.username,
            "displayName": s.display_name,
            "latitude": round(lat, 7),
            "longitude": round(lon, 7),
            "speed": round(speed_ms * 3.6 + rng.uniform(-0.5, 0.5), 1),
            "heading": round(heading, 0),
            "altitude": round(170 + rng.uniform(-3, 3), 1),
            "batteryLevel": battery,
            "chargingStatus": 0,
            "signalStrength": round(rng.uniform(-100, -60), 0),
            "accuracy": round(accuracy, 1),
            "visible": True,
            "status": "online",
            "geotrackingDisabled": False,
            "lastReport": ts,
            "lastReportDelay": int(now - ts),
        }

    # --- nyers API-válaszok (a valós Zello formátumában) --------------------

    def raw_location_get(self) -> dict[str, Any]:
        now = self._sim_now()
        locs = []
        for s in self._searchers:
            ts = self._last_report(s, now)
            if ts is not None:
                locs.append(self._raw_report(s, ts, now))
        return {"status": "OK", "code": "200", "total": len(locs), "returned": len(locs), "locations": locs}

    def raw_history(self, username: str, start_ts: int, end_ts: int) -> dict[str, Any]:
        now = self._sim_now()
        s = next((x for x in self._searchers if x.username == username), None)
        if s is None:
            return {"status": "Not found", "code": "404"}
        recs = []
        for ts in self._report_times(s, start_ts, min(end_ts, now)):
            r = self._raw_report(s, ts, now)
            recs.append({k: r[k] for k in ("latitude", "longitude", "batteryLevel", "chargingStatus", "speed", "lastReport", "accuracy")} | {"id": f"{s.idx}-{ts}"})
        return {"status": "OK", "code": "200", "total": len(recs), "returned": len(recs), "locations": recs}

    def raw_user_get(self) -> dict[str, Any]:
        users = [
            {"name": s.username, "full_name": s.display_name, "admin": False, "channels": ["Keresés"]}
            for s in self._searchers
        ]
        users.append({"name": "diszpecser", "full_name": "Diszpécser", "admin": True, "channels": ["Keresés"]})
        users.extend(getattr(self, "created_users", []))
        return {"status": "OK", "code": "200", "users": users}

    def demo_sectors(self) -> list[dict[str, Any]]:
        """A szimulált keresők szektorai GeoJSON Feature-ként (demóhoz)."""
        feats = []
        for s in self._searchers:
            x0, y0, x1, y1 = s.box
            ring = [self._to_latlon(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
            feats.append(
                {
                    "type": "Feature",
                    "properties": {"name": f"{s.idx + 1}. szektor", "searcher": s.username},
                    "geometry": {"type": "Polygon", "coordinates": [[[lon, lat] for lat, lon in ring]]},
                }
            )
        return feats

    # --- ZelloClient interfész ----------------------------------------------

    async def list_channels(self) -> list[str]:
        return ["Keresés", "Mentésirányítás", "Általános"]

    async def create_user(self, username: str, password: str, *, full_name: str = "", email: str = "",
                          channels: tuple[str, ...] = ()) -> None:
        from app.zello.errors import ZelloError

        created = self.__dict__.setdefault("created_users", [])
        if any(u["name"].lower() == username.lower() for u in self.raw_user_get()["users"]):
            raise ZelloError("405", "Resource already exists", "/user/save")
        created.append({"name": username, "full_name": full_name or username, "admin": False,
                        "channels": list(channels)})

    def set_target(self, username: str, lat: float, lon: float, start_ts: float | None = None) -> bool:
        """A szimulált kereső a megadott időponttól egyenesen a cél felé indul (irányítás teszteléséhez)."""
        if not any(s.username == username for s in self._searchers):
            return False
        self._targets[username] = (lat, lon, float(start_ts if start_ts is not None else self._clock()))
        return True

    def clear_target(self, username: str) -> None:
        self._targets.pop(username, None)

    def raw_history_metadata(self, start_ts: int, end_ts: int) -> dict[str, Any]:
        """Szimulált rádióforgalom (history/getmetadata formátumban)."""
        msgs = []
        base = int(self._t0)
        k0 = max(0, (start_ts - base) // MOCK_MSG_INTERVAL)
        k = k0
        while base + k * MOCK_MSG_INTERVAL <= min(end_ts, self._clock()):
            ts = base + k * MOCK_MSG_INTERVAL + 7
            if start_ts <= ts <= end_ts:
                s = self._searchers[k % len(self._searchers)]
                rng = random.Random(f"{self._seed}:radio:{k}")
                text = rng.choice(RADIO_PHRASES).format(cs=s.display_name.split()[0])
                msgs.append({
                    "id": 900000 + k, "type": "voice", "ts": ts, "sender": s.username,
                    "author_full_name": s.display_name, "recipient": "Keresés", "recipient_type": "channel",
                    "media_key": f"mock-{900000 + k}", "duration": 2000 + rng.randrange(6000),
                    "channel_users": [x.username for x in self._searchers],
                    # minden negyedik üzenetnél nincs Zello-átirat (a saját átíró ágat is lehessen tesztelni)
                    "transcription": "" if k % 4 == 3 else text,
                    "transcription_inaccurate": "yes" if k % 5 == 4 else "no",
                })
            k += 1
        return {"status": "OK", "code": "200", "total": len(msgs), "returned": len(msgs), "messages": msgs}

    async def get_message_history(self, start_ts: int, end_ts: int) -> list[ZelloHistoryMessage]:
        return parse_history_messages(self.raw_history_metadata(start_ts, end_ts))

    async def get_media(self, media_key: str, *, max_wait_s: float = 90.0) -> tuple[bytes, str]:
        """Rövid, rádiószerű sípolás WAV-ban (a lejátszás kipróbálásához)."""
        import io
        import struct
        import wave

        rate, secs = 8000, 1.2
        freq = 600 + (abs(hash(media_key)) % 5) * 100
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            frames = b"".join(
                struct.pack("<h", int(6000 * math.sin(2 * math.pi * freq * i / rate)) if (i // 1600) % 2 == 0 else 0)
                for i in range(int(rate * secs)))
            w.writeframes(frames)
        return buf.getvalue(), "wav"

    async def list_users(self) -> list[ZelloUser]:
        return parse_users(self.raw_user_get())

    async def get_locations(self) -> list[ZelloLocation]:
        return parse_locations(self.raw_location_get())

    async def get_user_history(self, username: str, start_ts: int, end_ts: int) -> list[ZelloLocation]:
        payload = self.raw_history(username, start_ts, end_ts)
        if payload.get("code") != "200":
            from app.zello.errors import ZelloError

            raise ZelloError(str(payload.get("code")), str(payload.get("status")), "history")
        return parse_history(payload, username)

    async def close(self) -> None:
        return None
