"""Háttér-pollozás: aktív bevetés alatt periodikusan lekéri a pozíciókat."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import Mission, Participant
from app.services.assignments import check_arrivals, log_arrival
from app.services.ingest import ingest_locations
from app.zello.base import ZelloClient
from app.zello.errors import ZelloError, ZelloHistoryUnavailable

log = logging.getLogger(__name__)


@dataclass
class PollerState:
    running: bool = False
    last_poll_at: int | None = None
    last_success_at: int | None = None
    last_error: str | None = None
    last_inserted: int = 0
    consecutive_errors: int = 0
    # None = még nem tudjuk, True/False = kipróbáltuk
    history_available: bool | None = None
    radio_available: bool | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def get_active_missions(db: Session) -> list[Mission]:
    """Az összes aktív bevetés (több helyszín / irányító párhuzamosan), legújabb elöl."""
    return list(db.scalars(select(Mission).where(Mission.status == "active").order_by(Mission.id.desc())))


def get_active_mission(db: Session) -> Mission | None:
    """A legutóbb indított aktív bevetés (visszafelé kompatibilis alapértelmezés)."""
    missions = get_active_missions(db)
    return missions[0] if missions else None


def overlapping_participants(db: Session, mission: Mission) -> dict[str, list[str]]:
    """Zello-felhasználó -> a többi aktív bevetés neve, ahol szintén résztvevő."""
    mine = {p.zello_username for p in mission.participants}
    if not mine:
        return {}
    rows = db.execute(
        select(Participant.zello_username, Mission.name)
        .join(Mission, Mission.id == Participant.mission_id)
        .where(Mission.status == "active", Mission.id != mission.id, Participant.zello_username.in_(mine))
    ).all()
    out: dict[str, list[str]] = {}
    for user, name in rows:
        out.setdefault(user, []).append(name)
    return out


async def backfill_history(
    client: ZelloClient,
    db: Session,
    mission: Mission,
    settings: Settings,
    state: PollerState,
) -> dict[str, int | bool | str]:
    """Pótolja a nyomvonalat a Zello history-ból. Ha nem elérhető, nem hiba."""
    end = mission.ended_at or int(time.time())
    users = db.scalars(select(Participant.zello_username).where(Participant.mission_id == mission.id)).all()
    total = 0
    for user in users:
        try:
            locs = await client.get_user_history(user, mission.started_at, end)
        except ZelloHistoryUnavailable as exc:
            state.history_available = False
            log.warning("Zello history nem elérhető (%s) – a pollozott nyomvonal marad", exc.code)
            return {"history_available": False, "inserted": total, "message": str(exc)}
        except ZelloError as exc:
            log.warning("History lekérés hiba (%s): %s", user, exc)
            continue
        state.history_available = True
        res = ingest_locations(
            db,
            mission,
            locs,
            accuracy_threshold_m=settings.accuracy_threshold_m,
            accuracy_mode=settings.accuracy_mode,
            source="history",
        )
        total += res.inserted
    log.info("History pótlás kész (bevetés #%d): %d új pont", mission.id, total)
    return {"history_available": bool(state.history_available), "inserted": total}


class Poller:
    def __init__(self, client: ZelloClient, sessions: sessionmaker[Session], settings: Settings) -> None:
        self.client = client
        self.sessions = sessions
        self.settings = settings
        self.state = PollerState()
        self._task: asyncio.Task[None] | None = None
        self.transcriber = None  # a main állítja be
        self._radio_task: asyncio.Task[None] | None = None
        self._radio_lock = asyncio.Lock()
        self._radio_queue: set[int] = set()
        self._radio_wake = asyncio.Event()
        self._wake = asyncio.Event()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="zello-poller")
        if self._radio_task is None:  # külön feladat: a hangletöltés soha ne akassza meg a pozíciókövetést
            self._radio_task = asyncio.create_task(self._radio_run(), name="zello-radio")

    async def stop(self) -> None:
        for attr in ("_task", "_radio_task"):
            task = getattr(self, attr)
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                setattr(self, attr, None)
        self.state.running = False

    def wake(self) -> None:
        """Azonnali lekérés (pl. bevetés indításakor)."""
        self._wake.set()

    async def poll_once(self) -> int:
        with self.sessions() as db:
            missions = get_active_missions(db)
            if not missions:
                return 0  # GDPR: aktív bevetés nélkül nem gyűjtünk adatot
            self.state.last_poll_at = int(time.time())
            try:
                locs = await self.client.get_locations()  # egy lekérés, minden bevetésnek
            except ZelloError as exc:
                self.state.last_error = str(exc)
                self.state.consecutive_errors += 1
                log.error("Pozíció-lekérés sikertelen: %s", exc)
                return 0
            total = 0
            for mission in missions:
                # az ingest csak az adott bevetés résztvevőinek pontjait menti
                res = ingest_locations(
                    db,
                    mission,
                    locs,
                    accuracy_threshold_m=self.settings.accuracy_threshold_m,
                    accuracy_mode=self.settings.accuracy_mode,
                )
                for a in check_arrivals(db, mission.id, self.settings.arrival_radius_m):
                    log_arrival(db, a)
                total += res.inserted
                log.debug(
                    "Poll #%d: %d új, %d duplikátum, %d rossz pontosságú, %d nem résztvevő",
                    mission.id,
                    res.inserted,
                    res.duplicates,
                    res.low_accuracy,
                    res.ignored_not_participant,
                )
            self.state.last_success_at = int(time.time())
            self.state.last_error = None
            self.state.consecutive_errors = 0
            self.state.last_inserted = total
            return total

    async def sync_radio(self, db: Session, mission: Mission, *, max_downloads: int | None = None):  # type: ignore[no-untyped-def]
        """Rádiónapló szinkron. Zár védi: egyszerre csak egy fut (kézi + háttér ne ütközzön)."""
        from app.services.radiolog import MAX_DOWNLOADS_PER_SYNC, sync_radio

        async with self._radio_lock:
            return await sync_radio(
                db, self.client, mission, audio_root=self.settings.audio_dir,
                app_user=self.settings.zello_username, default_channel=self.settings.zello_dispatch_channel,
                transcriber=self.transcriber,
                max_downloads=MAX_DOWNLOADS_PER_SYNC if max_downloads is None else max_downloads)

    def queue_radio(self, mission_id: int) -> None:
        """Lezárt bevetés hátralévő hanganyagainak letöltése a háttérben."""
        self._radio_queue.add(mission_id)
        self._radio_wake.set()

    async def radio_once(self) -> None:
        """Egy kör: az aktív bevetések + a sorban álló (lezárt) bevetések rádiónaplója."""
        with self.sessions() as db:
            active_ids = [m.id for m in get_active_missions(db)]
            ids = active_ids + [i for i in sorted(self._radio_queue) if i not in active_ids]
        for mid in ids:
            with self.sessions() as db:
                mission = db.get(Mission, mid)
                if mission is None:
                    self._radio_queue.discard(mid)
                    continue
                res = await self.sync_radio(db, mission)
                self.state.radio_available = res.available
                if mission.status != "active" and (not res.available or res.pending_audio == 0
                                                   or res.downloaded == 0):
                    self._radio_queue.discard(mid)  # kész, vagy nem halad – ne pörögjön

    async def _radio_run(self) -> None:
        while True:
            try:
                await self.radio_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 – a rádiónapló hibája semmit nem állíthat le
                log.exception("Rádiónapló szinkron hiba")
            delay = 5 if self._radio_queue else self.settings.radio_sync_seconds
            try:
                await asyncio.wait_for(self._radio_wake.wait(), timeout=delay)
            except TimeoutError:
                pass
            self._radio_wake.clear()

    async def _run(self) -> None:
        self.state.running = True
        log.info("Poller elindult (%d s)", self.settings.poll_interval_seconds)
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 – a loop nem állhat le
                log.exception("Váratlan hiba a pollozás közben")
            # hibák esetén visszafogottabb ütem (max. 5 perc)
            delay = self.settings.poll_interval_seconds * min(2**self.state.consecutive_errors, 10)
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
            except TimeoutError:
                pass
            self._wake.clear()
