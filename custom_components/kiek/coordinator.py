"""Polls the Pi for what's on the TV."""
from __future__ import annotations

import logging
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import KiekAuthError, KiekClient, KiekError
from .const import DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)
APPS_REFRESH = 300  # seconds: picks up web apps added on the TV


class KiekCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: KiekClient, info: dict) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=SCAN_INTERVAL, config_entry=entry)
        self.client = client
        self.info = info
        self.apps: list[dict] = []
        self._apps_at = 0.0

    async def _async_update_data(self) -> dict:
        try:
            status = await self.client.status()
        except KiekAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except KiekError as err:
            raise UpdateFailed(str(err)) from err
        if not self.apps or time.monotonic() - self._apps_at > APPS_REFRESH:
            await self.async_refresh_apps()
        return status

    async def async_refresh_apps(self) -> None:
        """Re-read the app list (built-in apps plus the ones added on the TV)."""
        try:
            apps = await self.client.apps()
        except KiekError:
            return
        if isinstance(apps, list):
            self.apps = apps
            self._apps_at = time.monotonic()
