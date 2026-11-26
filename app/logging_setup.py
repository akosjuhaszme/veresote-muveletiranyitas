"""Naplózás beállítása – érzékeny adatok kiszűrésével."""

from __future__ import annotations

import logging
import re

_SENSITIVE = re.compile(r"(?i)\b(sid|password|api_mac|api_key|token)=([^&\s\"']+)")


class RedactFilter(logging.Filter):
    """Biztonsági háló: ha egy log-üzenetben mégis megjelenne sid/jelszó/token, kitakarja."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        red = _SENSITIVE.sub(lambda m: f"{m.group(1)}=***", msg)
        if red != msg:
            record.msg, record.args = red, None
        return True


LOG_FILE = "app.log"
_FMT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(level: str = "INFO", log_dir: str = "") -> None:
    """Konzol + (ha ``log_dir`` meg van adva) forgó naplófájl: 5 × 2 MB, titkok kitakarva."""
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(_FMT))
    handler.addFilter(RedactFilter())
    root = logging.getLogger()
    for old in root.handlers:
        if isinstance(old, logging.FileHandler):
            old.close()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    if log_dir:
        from logging.handlers import RotatingFileHandler
        from pathlib import Path

        try:
            Path(log_dir).mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(Path(log_dir) / LOG_FILE, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
        except OSError as exc:
            root.warning("A naplófájl nem nyitható meg (%s) – csak konzolra naplózok", exc)
        else:
            fh.setFormatter(logging.Formatter(_FMT))
            fh.addFilter(RedactFilter())
            fh.setLevel(logging.INFO)
            root.addHandler(fh)
            # a kezeletlen szerverhibák (traceback) a uvicorn saját naplózóján mennek – azok is kerüljenek a fájlba
            uv = logging.getLogger("uvicorn")
            uv.handlers[:] = [h for h in uv.handlers if not isinstance(h, RotatingFileHandler)]
            uv.addHandler(fh)
    # a httpx INFO szinten a teljes URL-t (benne a sid-et) naplózná
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
