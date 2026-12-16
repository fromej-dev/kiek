"""Local.Cast: control your Raspberry Pi TV from Home Assistant."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import LocalCastAuthError, LocalCastClient, LocalCastError
from .const import CONF_TOKEN, DEFAULT_PORT
from .coordinator import LocalCastCoordinator

PLATFORMS = [Platform.MEDIA_PLAYER, Platform.REMOTE, Platform.BUTTON]

type LocalCastConfigEntry = ConfigEntry[LocalCastCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: LocalCastConfigEntry) -> bool:
    client = LocalCastClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data.get(CONF_PORT, DEFAULT_PORT),
        entry.data.get(CONF_TOKEN, ""),
    )
    try:
        info = await client.info()
        await client.status()  # also checks the password
    except LocalCastAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except LocalCastError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = LocalCastCoordinator(hass, entry, client, info)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LocalCastConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
