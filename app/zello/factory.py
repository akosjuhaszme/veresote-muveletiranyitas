"""Zello kliens létrehozása a konfiguráció alapján."""

from __future__ import annotations

import logging

from app.config import Settings
from app.zello.base import ZelloClient

log = logging.getLogger(__name__)


def create_zello_client(settings: Settings) -> ZelloClient:
    if settings.mock_mode:
        from app.zello.mock import MockZelloClient

        log.info("MOCK_MODE: szimulált Zello kliens (%d kereső)", settings.mock_searchers)
        return MockZelloClient(
            n_searchers=settings.mock_searchers,
            center=(settings.mock_center_lat, settings.mock_center_lon),
            speed_factor=settings.mock_speed_factor,
        )
    from app.zello.http_client import HttpZelloClient

    log.info("Valós Zello kliens: hálózat=%s", settings.zello_network)
    return HttpZelloClient(
        settings.zello_base_url,
        settings.zello_username,
        settings.zello_password.get_secret_value(),
        settings.zello_api_key.get_secret_value(),
        timeout=settings.zello_timeout_seconds,
    )
