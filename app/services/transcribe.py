"""Beszédfelismerés (opcionális): ha a Zello nem ad átiratot, helyben átírjuk (faster-whisper).

Bekapcsolás: ``TRANSCRIBE_ENGINE=whisper`` és ``pip install -r requirements-whisper.txt``.
A hang nem hagyja el a szervert. Az első futáskor a modell letöltődik (pl. small ≈ 500 MB).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)


class Transcriber(Protocol):
    name: str

    async def transcribe(self, path: Path) -> str: ...


class WhisperTranscriber:
    name = "whisper"

    def __init__(self, model: str = "small", language: str = "hu") -> None:
        self._model_name = model
        self._language = language
        self._model = None
        self._lock = asyncio.Lock()

    def _load(self):  # type: ignore[no-untyped-def]
        if self._model is None:
            from faster_whisper import WhisperModel  # opcionális függőség

            log.info("Whisper modell betöltése: %s (CPU, int8)", self._model_name)
            self._model = WhisperModel(self._model_name, device="cpu", compute_type="int8")
        return self._model

    def _run(self, path: Path) -> str:
        model = self._load()
        segments, _info = model.transcribe(str(path), language=self._language, vad_filter=True, beam_size=5)
        return " ".join(s.text.strip() for s in segments).strip()

    async def transcribe(self, path: Path) -> str:
        async with self._lock:  # egyszerre egy átírás – CPU-kímélés
            return await asyncio.to_thread(self._run, path)


def create_transcriber(engine: str, model: str, language: str) -> Transcriber | None:
    if engine == "whisper":
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            log.warning("TRANSCRIBE_ENGINE=whisper, de a faster-whisper nincs telepítve "
                        "(pip install -r requirements-whisper.txt) – saját átírás kikapcsolva")
            return None
        return WhisperTranscriber(model, language)
    return None
