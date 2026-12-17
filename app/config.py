"""Alkalmazás-konfiguráció környezeti változókból (.env)."""

from __future__ import annotations

import re
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import Request

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


MIN_SECRET_KEY_LEN = 32
# a README / példafájlok / tesztek SECRET_KEY-értékei – élesben tilosak
KNOWN_WEAK_SECRET_KEYS = frozenset({
    "csak-fejleszteshez", "dev", "test-secret", "secret", "changeme", "change-me", "secret-key", "titok",
    "ide-hosszu-veletlen-szoveg", "ide-hosszu-veletlen-szoveg-min-32-karakter",
})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Zello Work ---
    mock_mode: bool = Field(default=False, alias="MOCK_MODE")
    zello_network: str = Field(default="", alias="ZELLO_NETWORK")
    zello_username: str = Field(default="", alias="ZELLO_USERNAME")
    zello_password: SecretStr = Field(default=SecretStr(""), alias="ZELLO_PASSWORD")
    zello_api_key: SecretStr = Field(default=SecretStr(""), alias="ZELLO_API_KEY")
    zello_timeout_seconds: float = Field(default=15.0, alias="ZELLO_TIMEOUT_SECONDS")
    # Irányítás (Zello Channel API, WebSocket): alapértelmezett csatorna; bevetésenként felülírható
    zello_dispatch_channel: str = Field(default="", alias="ZELLO_DISPATCH_CHANNEL")
    zello_ws_url: str = Field(default="", alias="ZELLO_WS_URL")  # üres: wss://zellowork.io/ws/{ZELLO_NETWORK}
    arrival_radius_m: float = Field(default=25.0, alias="ARRIVAL_RADIUS_M")
    # A résztvevő-választóban NEM megjelenő Zello-fiókok (vesszővel); az app saját ZELLO_USERNAME-je mindig rejtett
    zello_hidden_users: str = Field(default="admin,echo", alias="ZELLO_HIDDEN_USERS")
    # Alaptérképek: beépített kulcsok (app/services/basemaps.py) + saját rétegek JSON-listája
    basemaps: str = Field(default="esri_clarity,lechner_2025,s2cloudless_2024", alias="BASEMAPS")
    extra_basemaps: str = Field(default="", alias="EXTRA_BASEMAPS")
    # (régi beállítás, továbbra is működik) saját légifotó / ortofotó WMS-réteg (pl. Lechner INSPIRE ortofotó), EPSG:3857-et kell tudnia
    ortho_wms_url: str = Field(default="", alias="ORTHO_WMS_URL")
    ortho_wms_layers: str = Field(default="", alias="ORTHO_WMS_LAYERS")
    ortho_wms_name: str = Field(default="Ortofotó (WMS)", alias="ORTHO_WMS_NAME")
    ortho_wms_attribution: str = Field(default="", alias="ORTHO_WMS_ATTRIBUTION")
    # Drón élőkép (MediaMTX: RTMP be → HLS ki). Üres kulcs = kikapcsolva.
    # Drón élőkép bekapcsolása (pilótánkénti csatornák a felületen). A régi egyetlen kulcs (DRONE_STREAM_KEY)
    # továbbra is működik a „drone” útvonalon, és önmagában is bekapcsolja a funkciót.
    drone_live_enabled: bool = Field(default=False, alias="DRONE_LIVE_ENABLED")
    drone_stream_key: SecretStr = Field(default=SecretStr(""), alias="DRONE_STREAM_KEY")
    mediamtx_hls_url: str = Field(default="http://mediamtx:8888", alias="MEDIAMTX_HLS_URL")
    mediamtx_api_url: str = Field(default="http://mediamtx:9997", alias="MEDIAMTX_API_URL")
    # a pilótának megjelenített RTMP-cím (pl. rtmp://192.168.1.20:1935 vagy rtmp://ic.example.org:1935)
    drone_rtmp_hint: str = Field(default="", alias="DRONE_RTMP_HINT")
    # drón-útvonal lefedettségi sávja (fél szélesség, m) – a kamera által belátott terület
    drone_coverage_buffer_m: float = Field(default=30.0, alias="DRONE_COVERAGE_BUFFER_M")
    # Rádiónapló
    radio_sync_seconds: int = Field(default=120, ge=30, alias="RADIO_SYNC_SECONDS")
    audio_dir: str = Field(default="./data/audio", alias="AUDIO_DIR")
    transcribe_engine: Literal["none", "whisper"] = Field(default="none", alias="TRANSCRIBE_ENGINE")
    whisper_model: str = Field(default="small", alias="WHISPER_MODEL")

    # --- Pollozás és szűrés ---
    poll_interval_seconds: int = Field(default=30, ge=5, alias="POLL_INTERVAL_SECONDS")
    accuracy_threshold_m: float = Field(default=50.0, alias="ACCURACY_THRESHOLD_M")
    # "flag": elmenti, de rossz pontosságúnak jelöli; "drop": el sem menti
    accuracy_mode: Literal["flag", "drop"] = Field(default="flag", alias="ACCURACY_MODE")

    # --- Térkép / riasztások ---
    stale_minutes: int = Field(default=5, alias="STALE_MINUTES")
    alert_no_report_minutes: int = Field(default=10, alias="ALERT_NO_REPORT_MINUTES")
    low_battery_percent: int = Field(default=20, alias="LOW_BATTERY_PERCENT")
    # a bejárt út két oldalán ennyi métert tekintünk átvizsgáltnak (gyalogos kereső: kb. 2–3 m látótávolság)
    coverage_buffer_m: float = Field(default=3.0, gt=0, alias="COVERAGE_BUFFER_M")
    # Ennél nagyobb ugrás két pont között (m) már nem számít bejárt útnak a lefedettségnél
    coverage_max_gap_m: float = Field(default=300.0, alias="COVERAGE_MAX_GAP_M")

    # --- Adatvédelem ---
    retention_days: int = Field(default=90, ge=1, alias="RETENTION_DAYS")

    # --- Web / biztonság ---
    database_url: str = Field(default="sqlite:///./data/zello_sar.db", alias="DATABASE_URL")
    secret_key: SecretStr = Field(default=SecretStr(""), alias="SECRET_KEY")
    admin_username: str = Field(default="", alias="ADMIN_USERNAME")
    admin_password: SecretStr = Field(default=SecretStr(""), alias="ADMIN_PASSWORD")
    session_max_age_hours: int = Field(default=12, alias="SESSION_MAX_AGE_HOURS")
    cookie_secure: bool = Field(default=True, alias="COOKIE_SECURE")
    changelog_path: str = Field(default=str(Path(__file__).resolve().parent.parent / "CHANGELOG.md"),
                                alias="CHANGELOG_PATH")
    # Csak Cloudflare Tunnel mögött! A kliens IP-t a CF-Connecting-IP fejlécből veszi (belépési korláthoz).
    trust_cf_connecting_ip: bool = Field(default=False, alias="TRUST_CF_CONNECTING_IP")

    # --- Mock ---
    mock_searchers: int = Field(default=8, ge=1, le=20, alias="MOCK_SEARCHERS")
    mock_center_lat: float = Field(default=47.65, alias="MOCK_CENTER_LAT")
    mock_center_lon: float = Field(default=19.28, alias="MOCK_CENTER_LON")
    # A szimulált keresők mozgásának gyorsítása (1 = sétatempó); az időbélyegek valósak
    mock_speed_factor: float = Field(default=1.0, gt=0, alias="MOCK_SPEED_FACTOR")

    # --- what3words (opcionális) ---
    w3w_api_key: SecretStr = Field(default=SecretStr(""), alias="W3W_API_KEY")
    w3w_language: str = Field(default="hu", alias="W3W_LANGUAGE")
    w3w_base_url: str = Field(default="https://api.what3words.com/v3", alias="W3W_BASE_URL")

    # --- visszajelzés → GitHub-issue (opcionális) ---
    # Szűk, „fine-grained” token: csak egy repó, csak Issues: Read and write. Üresen a funkció ki van kapcsolva.
    github_feedback_token: SecretStr = Field(default=SecretStr(""), alias="GITHUB_FEEDBACK_TOKEN")
    github_feedback_repo: str = Field(default="", pattern=r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?$",
                                      alias="GITHUB_FEEDBACK_REPO")  # pl. szervezet/repo

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    # tartós naplófájl mappája (Dockerben /data/logs); üresen csak konzolra naplóz
    log_dir: str = Field(default="", alias="LOG_DIR")

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        self.resolved_basemaps()  # hibás alaptérkép-beállításnál induláskor érthető hiba
        if not self.mock_mode:
            missing = [
                name
                for name, val in (
                    ("ZELLO_NETWORK", self.zello_network),
                    ("ZELLO_USERNAME", self.zello_username),
                    ("ZELLO_PASSWORD", self.zello_password.get_secret_value()),
                    ("ZELLO_API_KEY", self.zello_api_key.get_secret_value()),
                )
                if not val
            ]
            if not missing and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", self.zello_network):
                raise ValueError("Érvénytelen ZELLO_NETWORK (csak kisbetű, szám, kötőjel; pl. 'veresote')")
            if self.ortho_wms_url and not self.ortho_wms_url.startswith("https://"):
                raise ValueError("Az ORTHO_WMS_URL csak https:// lehet")
            if self.zello_ws_url and not self.zello_ws_url.startswith("wss://"):
                raise ValueError("A ZELLO_WS_URL csak wss:// lehet (titkosított kapcsolat)")
            if not self.secret_key.get_secret_value():
                missing.append("SECRET_KEY")
            if missing:
                raise ValueError(
                    "Hiányzó beállítás(ok): " + ", ".join(missing)
                    + " (Zello nélküli kipróbáláshoz: MOCK_MODE=true)"
                )
        if not self.mock_mode or self.cookie_secure:
            # Éles mód, vagy nyilvános HTTPS-címen (pl. tunnelen) futó mock/teszt: gyenge titokkal ne induljon.
            self._check_secrets()
        return self

    def _check_secrets(self) -> None:
        from app.auth import KNOWN_WEAK_PASSWORDS, check_password_strength

        problems: list[str] = []
        key = self.secret_key.get_secret_value()
        if key and (len(key) < MIN_SECRET_KEY_LEN or key.lower() in KNOWN_WEAK_SECRET_KEYS
                    or key.lower() in KNOWN_WEAK_PASSWORDS or len(set(key)) < 10):
            problems.append(
                f"a SECRET_KEY gyenge vagy példaérték (legalább {MIN_SECRET_KEY_LEN} véletlen karakter kell; "
                "generálás: python -c \"import secrets; print(secrets.token_urlsafe(48))\")")
        pw = self.admin_password.get_secret_value()
        if pw:
            try:
                check_password_strength(pw, self.admin_username, enforce_max=False)
            except ValueError as exc:
                problems.append(f"az ADMIN_PASSWORD nem elég erős: {str(exc)[:1].lower()}{str(exc)[1:]}")
        if problems:
            raise ValueError(
                "Az alkalmazás nem indul el, mert " + "; továbbá ".join(problems)
                + ". Javítsd a .env fájlban, majd indítsd újra.")

    def resolved_basemaps(self) -> list[dict]:
        from app.services.basemaps import resolve_basemaps

        return resolve_basemaps(self.basemaps, self.extra_basemaps, {
            "url": self.ortho_wms_url, "layers": self.ortho_wms_layers, "name": self.ortho_wms_name,
            "attribution": self.ortho_wms_attribution})

    def hidden_zello_users(self) -> set[str]:
        hidden = {u.strip().lower() for u in self.zello_hidden_users.split(",") if u.strip()}
        if self.zello_username:
            hidden.add(self.zello_username.strip().lower())
        return hidden

    @property
    def zello_base_url(self) -> str:
        return f"https://{self.zello_network}.zellowork.com"

    def effective_secret_key(self) -> str:
        key = self.secret_key.get_secret_value()
        if not key:
            # Fejlesztéshez: újraindításkor minden munkamenet érvénytelenné válik.
            key = _ephemeral_secret()
        return key


@lru_cache
def _ephemeral_secret() -> str:
    return secrets.token_urlsafe(48)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


def app_settings(request: Request) -> Settings:
    """FastAPI dependency: az adott alkalmazáspéldány beállításai."""
    return request.app.state.settings
