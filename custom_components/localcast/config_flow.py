"""Set up Local.Cast: found automatically on the network, or by address."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import LocalCastAuthError, LocalCastClient, LocalCastError
from .const import CONF_TOKEN, DEFAULT_PORT, DOMAIN

try:  # Home Assistant 2025.2+
    from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
except ImportError:  # older versions
    from homeassistant.components.zeroconf import ZeroconfServiceInfo


def _split_address(text: str, port: int) -> tuple[str, int]:
    """Accepts '192.168.1.50', '192.168.1.50:8080' or 'http://192.168.1.50:8080/'."""
    text = text.strip().removeprefix("http://").removeprefix("https://").split("/")[0]
    if text.count(":") == 1:
        host, _, p = text.partition(":")
        if p.isdigit():
            return host, int(p)
    return text, port


class LocalCastConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._port: int = DEFAULT_PORT
        self._name: str = "TV"

    async def _check(self, host: str, port: int, token: str) -> dict:
        client = LocalCastClient(async_get_clientsession(self.hass), host, port, token)
        info = await client.info()
        await client.status()  # needs the password, if one is set
        return info

    def _title(self, info: dict) -> str:
        name = info.get("hostname")
        return f"Local.Cast ({name})" if name else "Local.Cast"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = _split_address(user_input[CONF_HOST], user_input.get(CONF_PORT, DEFAULT_PORT))
            token = user_input.get(CONF_TOKEN, "").strip()
            try:
                info = await self._check(host, port, token)
            except LocalCastAuthError:
                errors["base"] = "invalid_auth"
            except LocalCastError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(info.get("id") or f"{host}:{port}")
                self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})
                return self.async_create_entry(
                    title=self._title(info), data={CONF_HOST: host, CONF_PORT: port, CONF_TOKEN: token}
                )
        schema = vol.Schema({
            vol.Required(CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")): str,
            vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
            vol.Optional(CONF_TOKEN, default=""): str,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        if discovery_info.ip_address and discovery_info.ip_address.version == 6:
            return self.async_abort(reason="not_ipv4")
        host, port = discovery_info.host, discovery_info.port or DEFAULT_PORT
        client = LocalCastClient(async_get_clientsession(self.hass), host, port)
        try:
            info = await client.info()
        except LocalCastError:
            return self.async_abort(reason="cannot_connect")
        await self.async_set_unique_id(info.get("id") or f"{host}:{port}")
        self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})
        self._host, self._port = host, port
        self._name = info.get("hostname") or "TV"
        self.context["title_placeholders"] = {"name": self._title(info)}
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input.get(CONF_TOKEN, "").strip()
            try:
                info = await self._check(self._host, self._port, token)
            except LocalCastAuthError:
                errors["base"] = "invalid_auth"
            except LocalCastError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(
                    title=self._title(info), data={CONF_HOST: self._host, CONF_PORT: self._port, CONF_TOKEN: token}
                )
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_TOKEN, default=""): str}),
            description_placeholders={"name": self._name, "host": f"{self._host}:{self._port}"},
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input.get(CONF_TOKEN, "").strip()
            try:
                await self._check(entry.data[CONF_HOST], entry.data.get(CONF_PORT, DEFAULT_PORT), token)
            except LocalCastAuthError:
                errors["base"] = "invalid_auth"
            except LocalCastError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}), errors=errors
        )
