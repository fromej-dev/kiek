"""Shared base for Local.Cast entities."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import LocalCastCoordinator


class LocalCastEntity(CoordinatorEntity[LocalCastCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: LocalCastCoordinator, key: str) -> None:
        super().__init__(coordinator)
        info = coordinator.info
        dev_id = info.get("id") or coordinator.config_entry.entry_id
        self._attr_unique_id = f"{dev_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, dev_id)},
            name=f"Local.Cast {info.get('hostname', '')}".strip(),
            manufacturer="Local.Cast",
            model="Raspberry Pi TV",
            sw_version=info.get("version"),
            configuration_url=coordinator.client.base,
        )

    @property
    def client(self):
        return self.coordinator.client

    async def _run(self, coro) -> None:
        """Run a command, then refresh so the UI updates right away."""
        await coro
        await self.coordinator.async_request_refresh()
