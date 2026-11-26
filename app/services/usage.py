"""Használati napló: melyik funkciót hányszor használták (naponta összesítve, személyes adat nélkül)."""

from __future__ import annotations

import logging
import time

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import UsageStat

log = logging.getLogger(__name__)

# funkció-kulcs → magyar megnevezés (csak ezek számolhatók; a kliens is csak ezeket küldheti)
FEATURES: dict[str, str] = {
    "mission_create": "Bevetés indítása",
    "mission_close": "Bevetés lezárása",
    "mission_delete": "Bevetés törlése",
    "history_backfill": "Előzmények pótlása",
    "participant_add": "Résztvevő hozzáadása",
    "team_add": "Csapat létrehozása",
    "role_set": "Szerep / hívójel beállítása",
    "sector_draw": "Szektor rajzolása",
    "sector_import": "Szektor import",
    "sector_edit": "Szektor szerkesztése",
    "poi_add": "Fix pont lerakása",
    "poi_move": "Fix pont áthelyezése",
    "poi_photo": "Fotó csatolása ponthoz (nyom)",
    "dispatch": "Irányítás célpontra",
    "dispatch_cancel": "Irányítás visszavonása",
    "track_import": "Nyomvonal import (GPX/FIT)",
    "export_gpx": "Export GPX",
    "export_kml": "Export KML",
    "export_geojson": "Export GeoJSON",
    "w3w_lookup": "what3words lekérés",
    "w3w_search": "what3words keresés",
    "w3w_suggest": "what3words javaslat (AutoSuggest)",
    "w3w_grid": "what3words rács",
    "coverage_recalc": "Lefedettség újraszámolása (puffer)",
    "feedback": "Visszajelzés küldése",
    "radio_sync": "Rádiónapló frissítése",
    "log_note": "Naplóbejegyzés írása",
    "log_open": "Rádiónapló megnyitása",
    "audio_play": "Rádióadás visszahallgatása",
    "drone_view": "Drón élőkép megnyitása",
    # csak kliens oldalon mérhető
    "playback": "Visszajátszás / időcsúszka",
    "layer_toggle": "Réteg ki/be kapcsolása",
    "focus_searcher": "Keresőre ugrás",
    "alerts_open": "Riasztások megnyitása",
    "panel_open_mobile": "Panel megnyitása mobilon",
}
CLIENT_FEATURES = frozenset({"playback", "layer_toggle", "focus_searcher", "alerts_open", "panel_open_mobile",
                             "w3w_grid", "coverage_recalc", "log_open", "audio_play", "drone_view"})


def track(db: Session, feature: str, n: int = 1) -> None:
    """Számláló növelése. Hiba esetén csak naplóz – a mérés soha nem akadályozhatja a munkát."""
    if feature not in FEATURES:
        return
    day = time.strftime("%Y-%m-%d", time.gmtime())
    try:
        stmt = sqlite_insert(UsageStat).values(day=day, feature=feature, count=n)
        stmt = stmt.on_conflict_do_update(index_elements=["day", "feature"],
                                          set_={"count": UsageStat.count + n})
        db.execute(stmt)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        log.debug("Használati napló írása sikertelen", exc_info=True)


def summary(db: Session, days: int = 90) -> list[dict[str, object]]:
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - days * 86400))
    rows = db.execute(
        select(UsageStat.feature, func.sum(UsageStat.count), func.count(UsageStat.day), func.max(UsageStat.day))
        .where(UsageStat.day >= since).group_by(UsageStat.feature)
    ).all()
    out = [{"feature": f, "label": FEATURES.get(f, f), "count": int(c), "days_used": int(d), "last_day": last}
           for f, c, d, last in rows]
    used = {r["feature"] for r in out}
    out += [{"feature": f, "label": lbl, "count": 0, "days_used": 0, "last_day": None}
            for f, lbl in FEATURES.items() if f not in used]
    out.sort(key=lambda r: (-int(r["count"]), str(r["label"])))  # type: ignore[arg-type]
    return out
