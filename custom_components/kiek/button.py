"""Handy buttons: back to the home screen, check for a Kiek update."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import KiekError
from .entity import KiekEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    c = entry.runtime_data
    async_add_entities([HomeButton(c), UpdateButton(c)])


class HomeButton(KiekEntity, ButtonEntity):
    _attr_translation_key = "home"
    _attr_icon = "mdi:home"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "home")

    async def async_press(self) -> None:
        try:
            await self._run(self.client.home())
        except KiekError as err:
            raise HomeAssistantError(str(err)) from err


class UpdateButton(KiekEntity, ButtonEntity):
    _attr_translation_key = "check_update"
    _attr_icon = "mdi:update"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "check_update")

    async def async_press(self) -> None:
        try:
            await self.client.check_update()
        except KiekError as err:
            raise HomeAssistantError(str(err)) from err
