"""A Zello-kliens interfésze és a közös adattípusok.

A valós (HTTP) és a mock kliens ugyanazt a :class:`ZelloClient` protokollt valósítja meg,
és mindkettő a Zello API nyers JSON válaszát alakítja át ugyanazokkal a parserekkel.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class ZelloLocation:
    username: str
    display_name: str
    latitude: float
    longitude: float
    last_report: int  # epoch s
    accuracy: float | None = None
    speed: float | None = None  # km/h
    heading: float | None = None
    altitude: float | None = None
    battery_level: float | None = None
    status: str | None = None
    last_report_delay: int | None = None


@dataclass(frozen=True, slots=True)
class ZelloUser:
    username: str
    full_name: str
    channels: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ZelloHistoryMessage:
    id: str
    type: str  # voice | image | call_alert | start_call | take_call | end_call
    ts: int
    sender: str
    sender_name: str = ""
    recipient: str | None = None
    recipient_type: str | None = None  # user | channel | dispatch_call
    media_key: str | None = None
    duration_ms: int | None = None
    channel_users: tuple[str, ...] = ()
    text: str | None = None
    transcription: str | None = None
    transcription_inaccurate: bool = False


@runtime_checkable
class ZelloClient(Protocol):
    async def list_users(self) -> list[ZelloUser]: ...

    async def list_channels(self) -> list[str]: ...

    async def get_locations(self) -> list[ZelloLocation]: ...

    async def get_user_history(self, username: str, start_ts: int, end_ts: int) -> list[ZelloLocation]:
        """Egy felhasználó helyelőzménye. ``ZelloHistoryUnavailable``-t dob, ha nincs engedélyezve."""
        ...

    async def close(self) -> None: ...


# --- Parserek (a Zello JSON-ból) -------------------------------------------------


def _f(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _i(value: Any) -> int | None:
    f = _f(value)
    return int(f) if f is not None else None


def parse_location(raw: dict[str, Any], *, username: str | None = None) -> ZelloLocation | None:
    """Egy ``locations`` elem átalakítása. Hiányzó koordináta/időbélyeg esetén ``None``."""
    lat, lon, ts = _f(raw.get("latitude")), _f(raw.get("longitude")), _i(raw.get("lastReport"))
    user = username or raw.get("username")
    if lat is None or lon is None or ts is None or not user:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return ZelloLocation(
        username=str(user),
        display_name=str(raw.get("displayName") or user),
        latitude=lat,
        longitude=lon,
        last_report=ts,
        accuracy=_f(raw.get("accuracy")),
        speed=_f(raw.get("speed")),
        heading=_f(raw.get("heading")),
        altitude=_f(raw.get("altitude")),
        battery_level=_f(raw.get("batteryLevel")),
        status=raw.get("status"),
        last_report_delay=_i(raw.get("lastReportDelay")),
    )


def parse_locations(payload: dict[str, Any]) -> list[ZelloLocation]:
    out: list[ZelloLocation] = []
    for raw in payload.get("locations") or []:
        if isinstance(raw, dict) and (loc := parse_location(raw)) is not None:
            out.append(loc)
    return out


def parse_history(payload: dict[str, Any], username: str) -> list[ZelloLocation]:
    """History válasz feldolgozása: JSON (``locations``) és GeoJSON FeatureCollection is."""
    out: list[ZelloLocation] = []
    if payload.get("type") == "FeatureCollection" or "features" in payload:
        for feat in payload.get("features") or []:
            geom = (feat or {}).get("geometry") or {}
            props = dict((feat or {}).get("properties") or {})
            coords = geom.get("coordinates") or []
            if geom.get("type") == "Point" and len(coords) >= 2:
                props.setdefault("longitude", coords[0])
                props.setdefault("latitude", coords[1])
            if (loc := parse_location(props, username=username)) is not None:
                out.append(loc)
        return out
    for raw in payload.get("locations") or []:
        if isinstance(raw, dict) and (loc := parse_location(raw, username=username)) is not None:
            out.append(loc)
    return out


def parse_users(payload: dict[str, Any]) -> list[ZelloUser]:
    users: list[ZelloUser] = []
    for raw in payload.get("users") or []:
        name = raw.get("name")
        if not name:
            continue
        users.append(
            ZelloUser(
                username=str(name),
                full_name=str(raw.get("full_name") or name),
                channels=tuple(raw.get("channels") or ()),
            )
        )
    return users


def parse_channels(payload: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for raw in payload.get("channels") or []:
        name = raw.get("name") if isinstance(raw, dict) else raw
        if name:
            out.append(str(name))
    return sorted(set(out), key=str.lower)


def parse_history_messages(payload: dict[str, Any]) -> list[ZelloHistoryMessage]:
    out: list[ZelloHistoryMessage] = []
    for raw in payload.get("messages") or []:
        if not isinstance(raw, dict) or raw.get("id") is None or not raw.get("sender"):
            continue
        ts = _i(raw.get("ts"))
        if ts is None:
            continue
        out.append(ZelloHistoryMessage(
            id=str(raw["id"]), type=str(raw.get("type") or "voice"), ts=ts, sender=str(raw["sender"]),
            sender_name=str(raw.get("author_full_name") or raw["sender"]),
            recipient=raw.get("recipient"), recipient_type=raw.get("recipient_type"),
            media_key=raw.get("media_key"), duration_ms=_i(raw.get("duration")),
            channel_users=tuple(raw.get("channel_users") or ()),
            # szöveges üzenet: text; kézi helyszín-üzenet (send_location): csak a visszafejtett cím (rgl) jön
            text=raw.get("text") or (raw.get("rgl") if raw.get("type") == "send_location" else None) or None,
            transcription=(raw.get("transcription") or None),
            transcription_inaccurate=str(raw.get("transcription_inaccurate", "")).lower() == "yes",
        ))
    return out
