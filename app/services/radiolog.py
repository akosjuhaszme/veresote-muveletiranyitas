"""Rádiónapló: a Zello rádióforgalom letöltése, hanganyag mentése, átírás."""

from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Mission, RadioMessage
from app.services.transcribe import Transcriber
from app.zello.errors import ZelloError

log = logging.getLogger(__name__)

MAX_DOWNLOADS_PER_SYNC = 30
MAX_AUDIO_ATTEMPTS = 5  # ennyi sikertelen letöltés után nem próbálkozik tovább (kézzel újraindítható)


@dataclass
class SyncResult:
    available: bool = True
    new_messages: int = 0
    downloaded: int = 0
    transcribed: int = 0
    pending_audio: int = 0  # még le nem töltött hanganyagok (a háttérfolyamat folytatja)
    failed_audio: int = 0  # többszöri próbálkozás után feladott hanganyagok
    message: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def mission_audio_dir(audio_root: str, mission_id: int) -> Path:
    return Path(audio_root) / str(int(mission_id))


def delete_mission_audio(audio_root: str, mission_id: int) -> None:
    d = mission_audio_dir(audio_root, mission_id)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
        log.info("Hanganyag törölve: bevetés #%d", mission_id)


def _relevant(msg: Any, participants: set[str], channels: set[str], app_user: str) -> bool:  # noqa: ARG001
    """Adattakarékosság: csak a bevetéshez tartozó forgalom (résztvevők, irányítási csatorna)."""
    if msg.recipient_type != "channel" and (msg.sender in participants or msg.recipient in participants):
        return True  # közvetlen (1:1) üzenet egy résztvevővel
    if msg.recipient_type == "channel":
        if channels:  # ha van irányítási csatorna, csak annak a forgalma
            return msg.recipient in channels
        return bool(participants.intersection(msg.channel_users))
    return False


async def sync_radio(db: Session, client: Any, mission: Mission, *, audio_root: str, app_user: str,
                     default_channel: str, transcriber: Transcriber | None,
                     max_downloads: int = MAX_DOWNLOADS_PER_SYNC) -> SyncResult:
    res = SyncResult()
    if not hasattr(client, "get_message_history"):
        return SyncResult(False, message="A Zello kliens nem támogatja az előzményeket")
    end = mission.ended_at or int(time.time())
    try:
        msgs = await client.get_message_history(mission.started_at, end)
    except ZelloError as exc:
        log.warning("Zello rádió-előzmény nem érhető el: %s", exc)
        return SyncResult(False, message=f"A Zello üzenet-előzmény nem érhető el ({exc.code}). "
                                         "Lehet, hogy a csomagban nincs Message Vault.")
    participants = {p.zello_username for p in mission.participants}
    channels = {c for c in (mission.dispatch_channel, default_channel) if c}
    existing = set(db.scalars(select(RadioMessage.zello_id).where(RadioMessage.mission_id == mission.id)))
    # a Zello átirata gyakran később készül el, mint ahogy az üzenet megjelenik: a várakozókat frissítjük
    waiting = {r.zello_id: r for r in db.scalars(select(RadioMessage).where(
        RadioMessage.mission_id == mission.id, RadioMessage.transcript_status.in_(("pending", "failed")),
        RadioMessage.transcript_source.is_(None)))}
    for m in msgs:
        late = waiting.get(m.id)
        if late is not None and m.transcription:
            late.transcript, late.transcript_source = m.transcription, "zello"
            late.transcript_status = "inaccurate" if m.transcription_inaccurate else "done"
            res.transcribed += 1
        if m.id in existing or m.type not in ("voice", "image", "call_alert", "send_location", "text_message") or not _relevant(
                m, participants, channels, app_user):
            continue
        rm = RadioMessage(
            mission_id=mission.id, zello_id=m.id, ts=m.ts,
            msg_type={"send_location": "location", "text_message": "text"}.get(m.type, m.type), sender=m.sender,
            recipient=m.recipient, recipient_type=m.recipient_type,
            channel=m.recipient if m.recipient_type == "channel" else None,
            duration_s=(m.duration_ms / 1000.0) if m.duration_ms else None, text=m.text, media_key=m.media_key,
        )
        if m.type == "voice":
            if m.transcription:
                rm.transcript, rm.transcript_source = m.transcription, "zello"
                rm.transcript_status = "inaccurate" if m.transcription_inaccurate else "done"
            else:
                rm.transcript_status = "pending"
        else:
            rm.transcript_status = "n/a"
        db.add(rm)
        res.new_messages += 1
    db.commit()

    # hanganyag letöltése (ami még nincs meg)
    todo = list(db.scalars(select(RadioMessage).where(
        RadioMessage.mission_id == mission.id, RadioMessage.msg_type == "voice",
        RadioMessage.media_key.is_not(None), RadioMessage.audio_file.is_(None),
        RadioMessage.audio_attempts < MAX_AUDIO_ATTEMPTS).order_by(RadioMessage.audio_attempts, RadioMessage.ts)
        .limit(max(0, max_downloads)))) if max_downloads > 0 else []
    adir = mission_audio_dir(audio_root, mission.id)
    for rm in todo:
        try:
            data, ext = await client.get_media(rm.media_key)
        except ZelloError as exc:
            rm.audio_attempts = (rm.audio_attempts or 0) + 1
            rm.audio_error = str(getattr(exc, "detail", "") or exc)[:300]
            gave_up = rm.audio_attempts >= MAX_AUDIO_ATTEMPTS
            log.warning("Hanganyag letöltése sikertelen (%s), %d. kísérlet%s: %s", rm.zello_id, rm.audio_attempts,
                        " – feladva" if gave_up else "", exc)
            db.commit()
            continue
        adir.mkdir(parents=True, exist_ok=True)
        safe_id = "".join(ch for ch in rm.zello_id if ch.isalnum() or ch in "-_")[:80] or str(rm.id)
        fname = f"{safe_id}.{ext}"
        (adir / fname).write_bytes(data)
        rm.audio_file = f"{mission.id}/{fname}"
        res.downloaded += 1
        db.commit()

    # saját átírás, ha a Zello nem adott
    if transcriber is not None:
        pending = list(db.scalars(select(RadioMessage).where(
            RadioMessage.mission_id == mission.id, RadioMessage.transcript_status == "pending",
            RadioMessage.audio_file.is_not(None)).order_by(RadioMessage.ts).limit(MAX_DOWNLOADS_PER_SYNC)))
        for rm in pending:
            try:
                text = await transcriber.transcribe(Path(audio_root) / rm.audio_file)  # type: ignore[arg-type]
            except Exception:  # noqa: BLE001
                log.exception("Átírás sikertelen (%s)", rm.zello_id)
                rm.transcript_status = "failed"
            else:
                rm.transcript, rm.transcript_source = text or "", transcriber.name
                rm.transcript_status = "done" if text else "failed"
                res.transcribed += 1
            db.commit()
    from sqlalchemy import func

    res.pending_audio = db.scalar(select(func.count()).select_from(RadioMessage).where(
        RadioMessage.mission_id == mission.id, RadioMessage.msg_type == "voice",
        RadioMessage.media_key.is_not(None), RadioMessage.audio_file.is_(None),
        RadioMessage.audio_attempts < MAX_AUDIO_ATTEMPTS)) or 0
    res.failed_audio = db.scalar(select(func.count()).select_from(RadioMessage).where(
        RadioMessage.mission_id == mission.id, RadioMessage.audio_file.is_(None),
        RadioMessage.audio_attempts >= MAX_AUDIO_ATTEMPTS)) or 0
    log.info("Rádiónapló szinkron (bevetés #%d): %d új, %d letöltve, %d átírva, %d hang vár",
             mission.id, res.new_messages, res.downloaded, res.transcribed, res.pending_audio)
    return res
