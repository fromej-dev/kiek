"""Diagnostics for Kiek (Settings → Devices → Kiek → Download diagnostics)."""
from __future__ import annotations

import re
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .api import KiekError
from .const import CONF_TOKEN

TO_REDACT = {CONF_TOKEN, "token"}


def _no_credentials(url: str) -> str:
    return re.sub(r"//[^/@\s]+@", "//**REDACTED**@", url or "")


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    try:
        update = await coordinator.client.update_status()
        update["source"] = _no_credentials(update.get("source", ""))
    except KiekError as err:
        update = {"error": str(err)}
    return {
        "entry": {"data": async_redact_data(dict(entry.data), TO_REDACT),
                  "options": async_redact_data(dict(entry.options), TO_REDACT)},
        "info": coordinator.info,
        "status": coordinator.data,
        "last_update_success": coordinator.last_update_success,
        "update": async_redact_data(update, TO_REDACT),
    }
