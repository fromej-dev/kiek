"""Polls the Pi for what's on the TV."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import KiekAuthError, KiekClient, KiekError
from .const import DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)


class KiekCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: KiekClient, info: dict) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=SCAN_INTERVAL, config_entry=entry)
        self.client = client
        self.info = info
        self.apps: list[dict] = []

    async def _async_update_data(self) -> dict:
        try:
            status = await self.client.status()
        except KiekAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except KiekError as err:
            raise UpdateFailed(str(err)) from err
        if not self.apps:
            try:
                self.apps = await self.client.apps()
            except KiekError:
                pass
        return status
