"""Irányítási feladatok: üzenetszöveg, irány/távolság, megérkezés-figyelés."""

from __future__ import annotations

import logging
import math
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Assignment, Participant
from app.services import mission_data as md

log = logging.getLogger(__name__)

DIRS = ["É", "ÉK", "K", "DK", "D", "DNy", "Ny", "ÉNy"]


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def compass(deg: float) -> str:
    return DIRS[int((deg + 22.5) // 45) % 8]


def fmt_dist(m: float) -> str:
    return f"{m / 1000:.1f} km" if m >= 1000 else f"{round(m / 10) * 10:.0f} m"


def maps_link(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/dir/?api=1&destination={quote(f'{lat:.6f},{lon:.6f}')}&travelmode=walking"


def nav_links(lat: float, lon: float, w3w: str | None = None) -> dict[str, str]:
    """Navigációs linkek a telefon saját appjaihoz (#7). A Zello a http(s) linkeket kattinthatóvá teszi;
    a ``geo:`` URI Androidon a telefon alapértelmezett navigációját (vagy választót) nyitja meg."""
    c = f"{lat:.6f},{lon:.6f}"
    out = {
        "geo": f"geo:{c}?q={c}",
        "apple": f"https://maps.apple.com/?daddr={c}&dirflg=w",
        "google": maps_link(lat, lon),
    }
    if w3w:
        out["w3w"] = f"https://w3w.co/{quote(w3w)}"
    return out


def build_text(*, who: str, label: str, lat: float, lon: float, note: str | None, w3w: str | None,
               from_pos: tuple[float, float] | None) -> str:
    lines = [f"🎯 {who}: menj ide – {label}"]
    if from_pos is not None:
        d = distance_m(from_pos[0], from_pos[1], lat, lon)
        lines.append(f"Távolság: {fmt_dist(d)} {compass(bearing_deg(from_pos[0], from_pos[1], lat, lon))} irányban "
                     f"({bearing_deg(from_pos[0], from_pos[1], lat, lon):.0f}°)")
    lines.append(f"Koordináta: {lat:.6f}, {lon:.6f}")
    if w3w:
        lines.append(f"what3words: ///{w3w}")
    if note:
        lines.append(f"Megjegyzés: {note}")
    links = nav_links(lat, lon, w3w)
    lines.append("Navigáció (koppints a linkre):")
    if "w3w" in links:
        lines.append(f"• what3words: {links['w3w']}")
    lines.append(f"• Android – telefon térképe: {links['geo']}")
    lines.append(f"• iPhone – Térképek: {links['apple']}")
    lines.append(f"• Google Maps: {links['google']}")
    lines.append("Ha odaértél, jelezd vissza!")
    return "\n".join(lines)


def check_arrivals(db: Session, mission_id: int, radius_m: float) -> list[Assignment]:
    """Aktív feladatok, amelyek keresője a célon belül van → ``arrived``. Visszaadja az újonnan érkezetteket."""
    active = list(db.scalars(select(Assignment).where(Assignment.mission_id == mission_id,
                                                      Assignment.status == "active")))
    if not active:
        return []
    good = md.latest_good_points(db, mission_id)
    arrived = []
    for a in active:
        p = db.get(Participant, a.participant_id)
        lp = good.get(p.zello_username) if p else None
        if lp is None or lp.ts < a.created_at:
            continue
        tol = radius_m + min(lp.accuracy or 0.0, 25.0)
        if distance_m(lp.lat, lp.lon, a.lat, a.lon) <= tol:
            a.status, a.arrived_at = "arrived", lp.ts
            arrived.append(a)
            log.info("Megérkezett: bevetés #%d, %s → %s", mission_id, p.display_name if p else "?", a.label)
    if arrived:
        db.commit()
    return arrived


def log_arrival(db: Session, a: Assignment) -> None:
    from app.services.events import log_event

    p = db.get(Participant, a.participant_id)
    who = p.display_name if p else "?"
    log_event(db, a.mission_id, "arrival", f"{who} megérkezett: {a.label}", participant_id=a.participant_id,
              lat=a.lat, lon=a.lon, ts=a.arrived_at)
