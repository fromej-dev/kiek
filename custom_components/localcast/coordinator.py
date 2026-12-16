"""Polls the Pi for what's on the TV."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import LocalCastAuthError, LocalCastClient, LocalCastError
from .const import DOMAIN, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)


class LocalCastCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: LocalCastClient, info: dict) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=SCAN_INTERVAL, config_entry=entry)
        self.client = client
        self.info = info
        self.apps: list[dict] = []

    async def _async_update_data(self) -> dict:
        try:
            status = await self.client.status()
        except LocalCastAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except LocalCastError as err:
            raise UpdateFailed(str(err)) from err
        if not self.apps:
            try:
                self.apps = await self.client.apps()
            except LocalCastError:
                pass
        return status
