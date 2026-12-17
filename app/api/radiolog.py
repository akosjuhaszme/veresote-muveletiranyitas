"""Rádiónapló: közös idővonal (rádióforgalom + az app eseményei), hanganyag, CSV."""

from __future__ import annotations

import csv
import io
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.feedback import _csv_safe
from app.auth import current_user
from app.config import Settings, app_settings
from app.db import get_db
from app.models import AppUser, Mission, MissionEvent, RadioMessage
from app.services.events import EVENT_KINDS, log_event
from app.services.roles import label_with_callsign

router = APIRouter(prefix="/api", tags=["radiolog"], dependencies=[Depends(current_user)])

AUDIO_TYPES = {"mp3": "audio/mpeg", "ogg": "audio/ogg", "opus": "audio/ogg", "wav": "audio/wav", "m4a": "audio/mp4"}


def _mission(db: Session, mid: int) -> Mission:
    m = db.get(Mission, mid)
    if m is None:
        raise HTTPException(404, "A bevetés nem található")
    return m


def _names(m: Mission) -> dict[str, str]:
    from app.api.missions import callsigns

    cs = callsigns(m)
    return {p.zello_username: label_with_callsign(cs.get(p.id), p.display_name) for p in m.participants}


def timeline(db: Session, m: Mission, *, include: set[str], q: str | None = None,
             who: str | None = None) -> list[dict[str, Any]]:
    names = _names(m)
    by_pid = {p.id: p.zello_username for p in m.participants}
    items: list[dict[str, Any]] = []
    if "radio" in include:
        for r in db.scalars(select(RadioMessage).where(RadioMessage.mission_id == m.id)):
            items.append({
                "kind": "radio", "id": r.id, "ts": r.ts, "type": r.msg_type, "sender": r.sender,
                "who": names.get(r.sender, r.sender),
                "to": (f"#{r.recipient}" if r.recipient_type == "channel" else names.get(r.recipient or "", r.recipient)),
                "duration_s": r.duration_s, "text": r.text, "transcript": r.transcript,
                "transcript_source": r.transcript_source, "transcript_status": r.transcript_status,
                "has_audio": bool(r.audio_file),
                "audio_failed": bool(not r.audio_file and r.media_key and (r.audio_attempts or 0) >= 5),
            })
    if "event" in include:
        for e in db.scalars(select(MissionEvent).where(MissionEvent.mission_id == m.id)):
            label, icon = EVENT_KINDS.get(e.kind, (e.kind, "•"))
            items.append({"kind": "event", "id": e.id, "ts": e.ts, "type": e.kind, "label": label, "icon": icon,
                          "actor": e.actor, "who": names.get(by_pid.get(e.participant_id or -1, ""), None),
                          "sender": by_pid.get(e.participant_id or -1), "text": e.text, "lat": e.lat, "lon": e.lon})
    if who:
        items = [i for i in items if i.get("sender") == who]
    if q:
        ql = q.lower()
        items = [i for i in items if ql in " ".join(str(i.get(k) or "") for k in
                                                     ("who", "to", "text", "transcript", "label", "actor")).lower()]
    items.sort(key=lambda i: (i["ts"], i["kind"], i["id"]))
    return items


@router.get("/missions/{mission_id}/log")
def get_log(mission_id: int, request: Request, types: str = Query(default="radio,event"),
            q: str | None = Query(default=None, max_length=100), who: str | None = Query(default=None, max_length=100),
            db: Session = Depends(get_db)) -> dict[str, Any]:
    m = _mission(db, mission_id)
    return {"items": timeline(db, m, include=set(types.split(",")), q=q, who=who),
            "transcriber": getattr(request.app.state, "transcriber", None) is not None,
            "history_available": request.app.state.poller.state.radio_available}


@router.post("/missions/{mission_id}/radio/sync")
async def sync(mission_id: int, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    m = _mission(db, mission_id)
    poller = request.app.state.poller
    # a kézi frissítés újra megpróbálja a korábban feladott hangokat is
    from sqlalchemy import update

    db.execute(update(RadioMessage).where(RadioMessage.mission_id == m.id, RadioMessage.audio_file.is_(None))
               .values(audio_attempts=0))
    db.commit()
    # a kézi frissítés gyors marad (max. 5 hang); a többit a háttérfolyamat tölti le
    res = await poller.sync_radio(db, m, max_downloads=5)
    poller.state.radio_available = res.available
    if res.available and res.pending_audio:
        poller.queue_radio(m.id)
    from app.services.usage import track

    track(db, "radio_sync")
    return res.as_dict()


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    client_op_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")
    client_ts: int | None = Field(default=None, ge=0)


@router.post("/missions/{mission_id}/log/note")
def add_note(mission_id: int, body: NoteIn, response: Response, db: Session = Depends(get_db),
             user: AppUser = Depends(current_user)) -> dict[str, Any]:
    m = _mission(db, mission_id)

    if body.client_op_id:
        existing = db.scalar(select(MissionEvent).where(
            MissionEvent.mission_id == m.id,
            MissionEvent.client_op_id == body.client_op_id
        ))
        if existing:
            return {"id": existing.id, "ts": existing.ts, "duplicate": True}

    now = int(time.time())
    ts = now
    if body.client_ts is not None:
        # 12 óra visszamenőleg, 60 mp előre engedélyezett
        if now - 12 * 3600 <= body.client_ts <= now + 60:
            ts = body.client_ts

    from sqlalchemy.exc import IntegrityError
    try:
        ev = log_event(db, m.id, "note", body.text.strip(), actor=user.username,
                       ts=ts, client_op_id=body.client_op_id)
        from app.services.usage import track
        track(db, "log_note")
        response.status_code = 201
        return {"id": ev.id, "ts": ev.ts, "duplicate": False}
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(MissionEvent).where(
            MissionEvent.mission_id == m.id,
            MissionEvent.client_op_id == body.client_op_id
        ))
        if existing:
            return {"id": existing.id, "ts": existing.ts, "duplicate": True}
        raise


@router.get("/radio/{rid}/audio")
def audio(rid: int, db: Session = Depends(get_db), settings: Settings = Depends(app_settings)) -> FileResponse:
    r = db.get(RadioMessage, rid)
    if r is None or not r.audio_file:
        raise HTTPException(404, "Nincs hanganyag")
    root = Path(settings.audio_dir).resolve()
    path = (root / r.audio_file).resolve()
    if root not in path.parents or not path.is_file():  # útvonal-bejárás ellen
        raise HTTPException(404, "Nincs hanganyag")
    ext = path.suffix.lstrip(".").lower()
    return FileResponse(path, media_type=AUDIO_TYPES.get(ext, "application/octet-stream"),
                        headers={"Cache-Control": "no-store"})


@router.get("/missions/{mission_id}/log.csv")
def log_csv(mission_id: int, db: Session = Depends(get_db)) -> Response:
    m = _mission(db, mission_id)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Budapest")  # a konténer órája UTC – a napló magyar idő szerint készül
    w.writerow(["Időpont (magyar idő)", "Típus", "Ki", "Kinek / hol", "Hossz (mp)", "Tartalom", "Átirat forrása",
                "Megjegyzés"])
    for i in timeline(db, m, include={"radio", "event"}):
        t = datetime.fromtimestamp(i["ts"], tz).strftime("%Y-%m-%d %H:%M:%S")
        if i["kind"] == "radio":
            content = i["transcript"] or i["text"] or ""
            src = {"zello": "Zello gépi átirat", "whisper": "saját gépi átirat"}.get(i["transcript_source"] or "", "")
            note = "pontatlan lehet" if i["transcript_status"] == "inaccurate" else ""
            kind = {"voice": "Rádió", "text": "Szöveges üzenet", "location": "Helyszín", "image": "Kép",
                    "call_alert": "Hívásjelzés"}.get(i["type"], i["type"])
            row = [t, kind, i["who"], i["to"], i["duration_s"] or "",
                   content, src, note]
        else:
            row = [t, i["label"], i["actor"] or i["who"] or "rendszer", "", "", i["text"], "", ""]
        w.writerow([_csv_safe(x) for x in row])
    fname = f"radionaplo_{m.id}.csv"
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})
