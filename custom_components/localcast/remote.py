"""The arrow pad, OK, Back and Home as a Home Assistant remote (remote.send_command)."""
from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from homeassistant.components.remote import ATTR_DELAY_SECS, ATTR_NUM_REPEATS, DEFAULT_DELAY_SECS, RemoteEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import LocalCastError
from .const import KEY_ALIASES
from .entity import LocalCastEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([LocalCastRemote(entry.runtime_data)])


class LocalCastRemote(LocalCastEntity, RemoteEntity):
    _attr_translation_key = "remote"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "remote")

    @property
    def is_on(self) -> bool:
        return True

    async def async_send_command(self, command: Iterable[str], **kwargs: Any) -> None:
        repeats = kwargs.get(ATTR_NUM_REPEATS, 1)
        delay = kwargs.get(ATTR_DELAY_SECS, DEFAULT_DELAY_SECS)
        try:
            for _ in range(repeats):
                for cmd in command:
                    name = cmd.strip().lower()
                    await self.client.key(KEY_ALIASES.get(name, name))
                    await asyncio.sleep(delay)
        except LocalCastError as err:
            raise HomeAssistantError(str(err)) from err
        await self.coordinator.async_request_refresh()
