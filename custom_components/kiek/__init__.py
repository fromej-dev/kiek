"""Kiek: control your Raspberry Pi TV from Home Assistant."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import KiekAuthError, KiekClient, KiekError
from .const import CONF_TOKEN, DEFAULT_PORT
from .coordinator import KiekCoordinator

PLATFORMS = [Platform.MEDIA_PLAYER, Platform.REMOTE, Platform.BUTTON, Platform.UPDATE]

type KiekConfigEntry = ConfigEntry[KiekCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: KiekConfigEntry) -> bool:
    client = KiekClient(
        async_get_clientsession(hass),
        entry.data[CONF_HOST],
        entry.data.get(CONF_PORT, DEFAULT_PORT),
        entry.data.get(CONF_TOKEN, ""),
    )
    try:
        info = await client.info()
        await client.status()  # also checks the password
    except KiekAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except KiekError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = KiekCoordinator(hass, entry, client, info)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.start_stream()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KiekConfigEntry) -> bool:
    await entry.runtime_data.stop_stream()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
