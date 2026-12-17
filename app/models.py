"""ORM modellek. Minden időbélyeg UTC epoch másodperc (int)."""

from __future__ import annotations

import time

from sqlalchemy import Boolean, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def now_ts() -> int:
    return int(time.time())


class AppUser(Base):
    """Koordinátor (a webes felület felhasználója)."""

    __tablename__ = "app_user"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(128))
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ts)
    # ideiglenes (admin által adott) jelszó: belépés után kötelező lecserélni
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    last_login_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_seen_version: Mapped[str | None] = mapped_column(String(40), nullable=True)


class TrustedDevice(Base):
    """Adminisztrátor által kijelölt offline-irányítógép."""

    __tablename__ = "trusted_device"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ts)
    last_seen_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class Mission(Base):
    __tablename__ = "mission"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | closed
    started_at: Mapped[int] = mapped_column(Integer, default=now_ts)
    ended_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    dispatch_channel: Mapped[str | None] = mapped_column(String(200), nullable=True)

    teams: Mapped[list[Team]] = relationship(back_populates="mission", cascade="all, delete-orphan", passive_deletes=True)
    participants: Mapped[list[Participant]] = relationship(
        back_populates="mission", cascade="all, delete-orphan", passive_deletes=True
    )
    sectors: Mapped[list[Sector]] = relationship(back_populates="mission", cascade="all, delete-orphan", passive_deletes=True)
    pois: Mapped[list[Poi]] = relationship(back_populates="mission", cascade="all, delete-orphan", passive_deletes=True)
    assignments: Mapped[list[Assignment]] = relationship(
        back_populates="mission", cascade="all, delete-orphan", passive_deletes=True
    )
    events: Mapped[list[MissionEvent]] = relationship(
        back_populates="mission", cascade="all, delete-orphan", passive_deletes=True
    )
    radio_messages: Mapped[list[RadioMessage]] = relationship(
        back_populates="mission", cascade="all, delete-orphan", passive_deletes=True
    )


class Team(Base):
    __tablename__ = "team"

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("mission.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    color: Mapped[str] = mapped_column(String(16), default="#e6194b")

    mission: Mapped[Mission] = relationship(back_populates="teams")


class Participant(Base):
    __tablename__ = "participant"
    __table_args__ = (UniqueConstraint("mission_id", "zello_username"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("mission.id", ondelete="CASCADE"), index=True)
    zello_username: Mapped[str] = mapped_column(String(100))
    display_name: Mapped[str] = mapped_column(String(200))
    color: Mapped[str] = mapped_column(String(16))
    team_id: Mapped[int | None] = mapped_column(ForeignKey("team.id", ondelete="SET NULL"), nullable=True)
    roles: Mapped[str] = mapped_column(String(200), default="")  # vesszővel: "medic,dog"
    callsign: Mapped[str | None] = mapped_column(String(60), nullable=True)  # kézi hívójel (felülírás)

    mission: Mapped[Mission] = relationship(back_populates="participants")


class LocationPoint(Base):
    __tablename__ = "location_point"
    __table_args__ = (
        UniqueConstraint("mission_id", "username", "ts", name="uq_point_mission_user_ts"),
        Index("ix_point_mission_ts", "mission_id", "ts"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("mission.id", ondelete="CASCADE"))
    username: Mapped[str] = mapped_column(String(100))
    ts: Mapped[int] = mapped_column(Integer)  # Zello lastReport
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    accuracy: Mapped[float | None] = mapped_column(Float, nullable=True)
    speed: Mapped[float | None] = mapped_column(Float, nullable=True)
    heading: Mapped[float | None] = mapped_column(Float, nullable=True)
    altitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    battery: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    low_accuracy: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(16), default="poll")  # poll | history
    received_at: Mapped[int] = mapped_column(Integer, default=now_ts)


class Sector(Base):
    __tablename__ = "sector"

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("mission.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    geometry: Mapped[str] = mapped_column(Text)  # GeoJSON geometry (Polygon/MultiPolygon), JSON szövegként
    team_id: Mapped[int | None] = mapped_column(ForeignKey("team.id", ondelete="SET NULL"), nullable=True)
    color: Mapped[str] = mapped_column(String(16), default="#3388ff")

    mission: Mapped[Mission] = relationship(back_populates="sectors")


class Poi(Base):
    """Fix pont a bevetés térképén (Műveletirányítás, elsősegélypont, WC, PLS, nyom…)."""

    __tablename__ = "poi"

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("mission.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_op_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ts)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # nyom / talált tárgy adatlapja (#2)
    found_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    found_at: Mapped[int | None] = mapped_column(Integer, nullable=True)

    mission: Mapped[Mission] = relationship(back_populates="pois")
    photos: Mapped[list[PoiPhoto]] = relationship(cascade="all, delete-orphan", passive_deletes=True,
                                                  order_by="PoiPhoto.id")


class ImageBlobMixin:
    """Adatbázisban tárolt kép közös oszlopai (visszajelzés-képernyőkép, nyom-fotó) – így a mentés is
    tartalmazza őket, és a szülővel együtt törlődnek. Ellenőrzés: app/services/images.py."""

    id: Mapped[int] = mapped_column(primary_key=True)
    mime: Mapped[str] = mapped_column(String(32))
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ts)


class PoiPhoto(ImageBlobMixin, Base):
    """Fotó egy ponthoz (pl. talált tárgy). A bevetéssel együtt törlődik (megőrzési idő)."""

    __tablename__ = "poi_photo"

    poi_id: Mapped[int] = mapped_column(ForeignKey("poi.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Assignment(Base):
    """Irányítás: egy kereső elküldése egy célpontra."""

    __tablename__ = "assignment"

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("mission.id", ondelete="CASCADE"), index=True)
    participant_id: Mapped[int] = mapped_column(ForeignKey("participant.id", ondelete="CASCADE"), index=True)
    poi_id: Mapped[int | None] = mapped_column(ForeignKey("poi.id", ondelete="SET NULL"), nullable=True)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    label: Mapped[str] = mapped_column(String(100))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | arrived | cancelled
    created_at: Mapped[int] = mapped_column(Integer, default=now_ts)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    arrived_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sent_via_zello: Mapped[bool] = mapped_column(Boolean, default=False)
    send_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    mission: Mapped[Mission] = relationship(back_populates="assignments")


class Feedback(Base):
    """Pilot-visszajelzés a koordinátoroktól (mi nem működött, mi hiányzik)."""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    # a visszajelzés a bevetés törlése után is megmarad (az apphoz szól, nem a bevetéshez)
    mission_id: Mapped[int | None] = mapped_column(ForeignKey("mission.id", ondelete="SET NULL"), nullable=True)
    mission_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    category: Mapped[str] = mapped_column(String(16), default="egyeb")  # hiba | hianyzik | otlet | egyeb
    text: Mapped[str] = mapped_column(Text)
    context: Mapped[str | None] = mapped_column(String(200), nullable=True)  # pl. melyik fülön, milyen eszközön
    author: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ts)
    app_version: Mapped[str | None] = mapped_column(String(40), nullable=True)  # melyik verzióban írták
    issue_number: Mapped[int | None] = mapped_column(Integer, nullable=True)  # automatikusan nyitott GitHub-issue
    status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    fixed_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    images: Mapped[list[FeedbackImage]] = relationship(cascade="all, delete-orphan", passive_deletes=True,
                                                       order_by="FeedbackImage.id")


class FeedbackImage(ImageBlobMixin, Base):
    """Képernyőkép a visszajelzéshez."""

    __tablename__ = "feedback_image"

    feedback_id: Mapped[int] = mapped_column(ForeignKey("feedback.id", ondelete="CASCADE"), index=True)


class UsageStat(Base):
    """Funkció-használati számláló naponta – személyes adat nélkül (se felhasználó, se bevetés)."""

    __tablename__ = "usage_stat"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)  # YYYY-MM-DD (UTC)
    feature: Mapped[str] = mapped_column(String(40), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class MissionEvent(Base):
    """A bevetés eseménynaplója (irányítás, megérkezés, pontok, import, lezárás…)."""

    __tablename__ = "mission_event"
    __table_args__ = (Index("ix_event_mission_ts", "mission_id", "ts"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("mission.id", ondelete="CASCADE"))
    ts: Mapped[int] = mapped_column(Integer, default=now_ts)
    kind: Mapped[str] = mapped_column(String(32))
    actor: Mapped[str | None] = mapped_column(String(64), nullable=True)  # koordinátor vagy None = rendszer
    participant_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    client_op_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    text: Mapped[str] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)

    mission: Mapped[Mission] = relationship(back_populates="events")


class RadioMessage(Base):
    """Zello rádióforgalom (az előzmény-API-ból), hanganyaggal és átirattal."""

    __tablename__ = "radio_message"
    __table_args__ = (
        UniqueConstraint("mission_id", "zello_id", name="uq_radio_mission_zid"),
        Index("ix_radio_mission_ts", "mission_id", "ts"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("mission.id", ondelete="CASCADE"))
    zello_id: Mapped[str] = mapped_column(String(100))
    ts: Mapped[int] = mapped_column(Integer)
    msg_type: Mapped[str] = mapped_column(String(16))  # voice | text | image | location | alert
    sender: Mapped[str] = mapped_column(String(100))
    recipient: Mapped[str | None] = mapped_column(String(200), nullable=True)
    recipient_type: Mapped[str | None] = mapped_column(String(16), nullable=True)  # channel | user
    channel: Mapped[str | None] = mapped_column(String(200), nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)  # szöveges üzenet tartalma
    media_key: Mapped[str | None] = mapped_column(String(200), nullable=True)
    audio_file: Mapped[str | None] = mapped_column(String(300), nullable=True)  # relatív útvonal a hangtárban
    audio_attempts: Mapped[int] = mapped_column(Integer, default=0)  # sikertelen letöltési kísérletek
    audio_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcript_source: Mapped[str | None] = mapped_column(String(16), nullable=True)  # zello | whisper | mock
    transcript_status: Mapped[str] = mapped_column(String(16), default="none")  # none|pending|done|failed|n/a

    mission: Mapped[Mission] = relationship(back_populates="radio_messages")


class DroneStream(Base):
    """Drón élőkép-csatorna egy pilótának. Bevetésektől független és állandó, így a pilóta a DJI Fly-ban
    egyszer állítja be. A ``path`` a MediaMTX útvonal, a ``stream_key`` az adás jelszava, a ``pilot_token``
    a belépés nélküli pilóta-oldal titkos azonosítója."""

    __tablename__ = "drone_stream"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    zello_username: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    path: Mapped[str] = mapped_column(String(40), unique=True)
    stream_key: Mapped[str] = mapped_column(String(64))
    pilot_token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[int] = mapped_column(Integer, default=now_ts)


class AppSetting(Base):
    """A felületről módosítható beállítások (kulcs–érték)."""

    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
