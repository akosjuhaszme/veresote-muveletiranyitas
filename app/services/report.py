"""Diagnosztikai jelentés a pilothoz: hibák a naplóból, visszajelzések, használat, bevetések.

A kimenet megosztható: jelszót, kulcsot, munkamenet-azonosítót, pozíciót nem tartalmaz
(a naplót eleve a kitakaró szűrő írja, a jelentés pedig csak összesít).
"""

from __future__ import annotations

import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.logging_setup import LOG_FILE
from app.version import version_string
from app.models import Feedback, LocationPoint, Mission, MissionEvent, RadioMessage
from app.services.usage import summary

LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ (\w+)\s+([\w.]+): (.*)$")
NUM_RE = re.compile(r"\d+")


def read_log_lines(log_dir: str, since_ts: float) -> list[tuple[float, str, str, str]]:
    """(időbélyeg, szint, naplózó, üzenet) a megadott időpont óta, időrendben."""
    out: list[tuple[float, str, str, str]] = []
    if not log_dir:
        return out
    files = sorted(Path(log_dir).glob(LOG_FILE + "*"), key=lambda p: p.stat().st_mtime)
    for f in files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            m = LINE_RE.match(line)
            if not m:
                continue
            try:
                ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
            except ValueError:
                continue
            if ts >= since_ts:
                out.append((ts, m.group(2), m.group(3), m.group(4)))
    out.sort(key=lambda x: x[0])
    return out


def build_report(db: Session, log_dir: str, days: int = 7, now: float | None = None) -> str:
    now = now or time.time()
    since = now - days * 86400
    L: list[str] = [f"# VeresÖTE Műveletirányítás – diagnosztikai jelentés ({days} nap)",
                    f"Készült: {datetime.fromtimestamp(now).strftime('%Y-%m-%d %H:%M')} (szerveridő)",
                    f"Verzió: {version_string()}", ""]

    # --- bevetések ---
    missions = list(db.scalars(select(Mission).where(Mission.started_at >= since).order_by(Mission.started_at)))
    L.append(f"## Bevetések ({len(missions)})")
    for m in missions:
        pts = db.scalar(select(func.count()).select_from(LocationPoint).where(LocationPoint.mission_id == m.id)) or 0
        ev = db.scalar(select(func.count()).select_from(MissionEvent).where(MissionEvent.mission_id == m.id)) or 0
        rad = db.scalar(select(func.count()).select_from(RadioMessage).where(RadioMessage.mission_id == m.id)) or 0
        dur = ((m.ended_at or int(now)) - m.started_at) // 60
        L.append(f"- #{m.id} [{m.status}] {datetime.fromtimestamp(m.started_at).strftime('%m-%d %H:%M')}, "
                 f"{dur} perc, {len(m.participants)} résztvevő, {pts} pont, {len(m.sectors)} szektor, "
                 f"{len(m.pois)} fix pont, {len(m.assignments)} irányítás, {ev} esemény, {rad} rádióüzenet")
    if not missions:
        L.append("- nem volt")

    # --- napló ---
    lines = read_log_lines(log_dir, since)
    bad = [x for x in lines if x[1] in ("WARNING", "ERROR", "CRITICAL")]
    client = [x for x in bad if x[2] == "app.client"]
    server = [x for x in bad if x[2] != "app.client"]
    L += ["", f"## Napló: {len(lines)} sor, ebből {len(server)} szerver-figyelmeztetés/hiba, "
              f"{len(client)} böngészőhiba" + ("" if log_dir else "  (LOG_DIR nincs beállítva – nincs naplófájl!)")]
    if server:
        L.append("### Leggyakoribb szerver-üzenetek")
        top = Counter((lvl, name, NUM_RE.sub("N", msg)[:160]) for _, lvl, name, msg in server).most_common(12)
        for (lvl, name, msg), n in top:
            L.append(f"- {n}× [{lvl}] {name}: {msg}")
        L.append("### Utolsó 15 szerver-üzenet")
        for ts, lvl, name, msg in server[-15:]:
            L.append(f"- {datetime.fromtimestamp(ts).strftime('%m-%d %H:%M:%S')} [{lvl}] {name}: {msg[:300]}")
    if client:
        L.append("### Böngészőhibák (legfeljebb 15)")
        for ts, _lvl, _name, msg in client[-15:]:
            L.append(f"- {datetime.fromtimestamp(ts).strftime('%m-%d %H:%M:%S')} {msg[:400]}")

    # --- visszajelzések ---
    fb = list(db.scalars(select(Feedback).where(Feedback.created_at >= since).order_by(Feedback.created_at)))
    L += ["", f"## Visszajelzések ({len(fb)})"]
    for f in fb:
        L.append(f"- {datetime.fromtimestamp(f.created_at).strftime('%m-%d %H:%M')} [{f.category}] "
                 f"{f.author or '?'} ({f.context or '-'}): {' '.join(f.text.split())[:500]}")
    if not fb:
        L.append("- nem érkezett")

    # --- használat ---
    use = summary(db, days)
    used = [u for u in use if u["count"]]
    L += ["", f"## Használat ({len(used)} funkció használva, {len(use) - len(used)} nem)"]
    for u in used:
        L.append(f"- {u['count']}× {u['label']} ({u['days_used']} napon)")
    unused = [str(u["label"]) for u in use if not u["count"]]
    if unused:
        L.append("- Nem használt: " + ", ".join(unused))
    return "\n".join(L) + "\n"
