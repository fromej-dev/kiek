"""Update entity for the Kiek app on the Pi (installed from its git repository)."""
from __future__ import annotations

import logging
import re
import time
from datetime import timedelta
from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import KiekAuthError, KiekError
from .const import DOMAIN
from .entity import KiekEntity

_LOGGER = logging.getLogger(__name__)

SLOW = timedelta(minutes=30)
FAST = timedelta(seconds=10)
CHECK_EVERY = 12 * 3600  # ask the Pi to look for a new version when its last look is older than this
BUSY_STATES = ("checking", "updating")
GITHUB = re.compile(r"github\.com[/:]([^/]+)/([^/]+?)(?:\.git)?/?$")


def _hash(version: str | None) -> str | None:
    """'abc1234 · subject · 2026-12-01' -> 'abc1234' (the format of the Pi's VERSION file)."""
    return version.split(" · ")[0].strip() if version else None


class KiekUpdateCoordinator(DataUpdateCoordinator[dict]):
    """Polls /api/update slowly, and quickly while a check or install runs."""

    def __init__(self, hass: HomeAssistant, main) -> None:
        super().__init__(hass, _LOGGER, name=f"{DOMAIN}_update", update_interval=SLOW,
                         config_entry=main.config_entry)
        self.client = main.client
        self.info = main.info
        self._busy_until = 0.0  # we asked the Pi for something; poll fast until then

    def expect_activity(self, seconds: float = 120) -> None:
        self._busy_until = time.monotonic() + seconds
        self.update_interval = FAST

    def _busy(self, st: dict) -> bool:
        return st.get("state") in BUSY_STATES or time.monotonic() < self._busy_until

    async def _async_update_data(self) -> dict:
        try:
            st = await self.client.update_status()
        except KiekAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except KiekError as err:
            if self.data and time.monotonic() < self._busy_until:
                return self.data  # Kiek restarts while it installs an update
            raise UpdateFailed(str(err)) from err
        if (st.get("available") and not self._busy(st)
                and time.time() - (st.get("checked") or 0) > CHECK_EVERY):
            try:
                await self.client.check_update(check_only=True)
                self.expect_activity(60)
            except KiekError as err:
                _LOGGER.debug("Couldn't ask Kiek to look for updates: %s", err)
        self.update_interval = FAST if self._busy(st) else SLOW
        return st


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = KiekUpdateCoordinator(hass, entry.runtime_data)
    await coordinator.async_refresh()
    async_add_entities([KiekUpdate(coordinator)])


class KiekUpdate(KiekEntity, UpdateEntity):
    _attr_translation_key = "software"
    _attr_title = "Kiek"
    _attr_supported_features = UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS

    def __init__(self, coordinator: KiekUpdateCoordinator) -> None:
        super().__init__(coordinator, "update")

    @property
    def _st(self) -> dict:
        return self.coordinator.data or {}

    @property
    def available(self) -> bool:
        return super().available and bool(self._st.get("available"))

    @property
    def installed_version(self) -> str | None:
        return _hash(self._st.get("version"))

    @property
    def latest_version(self) -> str | None:
        return _hash(self._st.get("latest"))

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        return latest_version != installed_version  # git hashes: any other commit is the newer one

    @property
    def in_progress(self) -> bool:
        st = self._st
        return st.get("state") == "updating" or (st.get("state") == "checking" and st.get("mode") != "check")

    @property
    def release_summary(self) -> str | None:
        latest = self._st.get("latest") or ""
        parts = latest.split(" · ")
        lines = [parts[1]] if len(parts) > 1 else []
        if self._st.get("message"):
            lines.append(f"Last update: {self._st['message']}")
        return "\n\n".join(lines)[:255] or None

    @property
    def release_url(self) -> str | None:
        m = GITHUB.search(self._st.get("source") or "")
        old, new = self.installed_version, self.latest_version
        if not m or not new:
            return None
        base = f"https://github.com/{m.group(1)}/{m.group(2)}"
        if old and old != new and re.fullmatch(r"[0-9a-f]{4,40}", old):
            return f"{base}/compare/{old}...{new}"
        return f"{base}/commit/{new}"

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        try:
            await self.client.check_update()
        except KiekError as err:
            raise HomeAssistantError(str(err)) from err
        self.coordinator.expect_activity(180)
        await self.coordinator.async_request_refresh()
