"""Shared base for Kiek entities."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import KiekCoordinator


def device_name(info: dict) -> str:
    host = (info.get("hostname") or "").strip()
    return "Kiek" if host.lower() in ("", "kiek", "raspberrypi") else f"Kiek ({host})"


class KiekEntity(CoordinatorEntity[KiekCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: KiekCoordinator, key: str) -> None:
        super().__init__(coordinator)
        info = coordinator.info
        dev_id = info.get("id") or coordinator.config_entry.entry_id
        self._attr_unique_id = f"{dev_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, dev_id)},
            name=device_name(info),
            manufacturer="Kiek",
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
