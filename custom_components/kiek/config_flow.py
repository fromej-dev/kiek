"""Set up Kiek: found automatically on the network, or by address."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import re
from urllib.parse import unquote

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import KiekAuthError, KiekClient, KiekError
from .const import CONF_TOKEN, DEFAULT_PORT, DOMAIN
from .entity import device_name

try:  # Home Assistant 2025.2+
    from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
except ImportError:  # older versions
    from homeassistant.components.zeroconf import ZeroconfServiceInfo


def _split_address(text: str, port: int) -> tuple[str, int]:
    """Accepts '192.168.1.50', '192.168.1.50:8080' or 'http://192.168.1.50:8080/'."""
    text = re.split(r"[/?#]", text.strip().removeprefix("http://").removeprefix("https://"))[0]
    if text.count(":") == 1:
        host, _, p = text.partition(":")
        if p.isdigit():
            return host, int(p)
    return text, port


def _token_from(text: str) -> str:
    """The password in a link from the TV's QR code (http://<tv>:8080/#token=...), or the text itself."""
    text = (text or "").strip()
    m = re.search(r"[#?&]token=([^&#\s]+)", text)
    return unquote(m.group(1)).strip() if m else text


class KiekConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._port: int = DEFAULT_PORT
        self._name: str = "TV"

    async def _check(self, host: str, port: int, token: str) -> dict:
        client = KiekClient(async_get_clientsession(self.hass), host, port, token)
        info = await client.info()
        await client.status()  # needs the password, if one is set
        return info

    def _title(self, info: dict) -> str:
        return device_name(info)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = _split_address(user_input[CONF_HOST], user_input.get(CONF_PORT, DEFAULT_PORT))
            token = _token_from(user_input.get(CONF_TOKEN, ""))
            if not token and "token=" in user_input[CONF_HOST]:  # the whole link from the TV was pasted
                token = _token_from(user_input[CONF_HOST])
            try:
                info = await self._check(host, port, token)
            except KiekAuthError:
                errors["base"] = "invalid_auth"
            except KiekError:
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
        client = KiekClient(async_get_clientsession(self.hass), host, port)
        try:
            info = await client.info()
        except KiekError:
            return self.async_abort(reason="cannot_connect")
        await self.async_set_unique_id(info.get("id") or f"{host}:{port}")
        self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})
        self._host, self._port = host, port
        self._name = info.get("hostname") or "TV"
        self.context["title_placeholders"] = {"name": self._title(info)}
        # Discovery finds the TV without its password. Ask for it when the TV has one:
        # newer Pis say so in /api/info, older ones answer 401 on /api/status.
        needs_password = info.get("auth")
        if needs_password is None:
            try:
                await client.status()
                needs_password = False
            except KiekAuthError:
                needs_password = True
            except KiekError:
                needs_password = False  # checked again when the user confirms
        if needs_password:
            return await self.async_step_zeroconf_auth()
        return await self.async_step_zeroconf_confirm()

    async def _finish_zeroconf(self, token: str, errors: dict[str, str]) -> ConfigFlowResult | None:
        try:
            info = await self._check(self._host, self._port, token)
        except KiekAuthError:
            errors["base"] = "invalid_auth"
        except KiekError:
            errors["base"] = "cannot_connect"
        else:
            return self.async_create_entry(
                title=self._title(info), data={CONF_HOST: self._host, CONF_PORT: self._port, CONF_TOKEN: token}
            )
        return None

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A TV without a password: just confirm."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if result := await self._finish_zeroconf("", errors):
                return result
            if errors.get("base") == "invalid_auth":  # got a password in the meantime
                return await self.async_step_zeroconf_auth()
        return self.async_show_form(
            step_id="zeroconf_confirm",
            description_placeholders={"name": self._name, "host": f"{self._host}:{self._port}"},
            errors=errors,
        )

    async def async_step_zeroconf_auth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A TV with a password: ask for the one shown on the TV."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if result := await self._finish_zeroconf(_token_from(user_input.get(CONF_TOKEN, "")), errors):
                return result
        return self.async_show_form(
            step_id="zeroconf_auth",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}),
            description_placeholders={"name": self._name, "host": f"{self._host}:{self._port}"},
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = _token_from(user_input.get(CONF_TOKEN, ""))
            try:
                await self._check(entry.data[CONF_HOST], entry.data.get(CONF_PORT, DEFAULT_PORT), token)
            except KiekAuthError:
                errors["base"] = "invalid_auth"
            except KiekError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}),
            description_placeholders={"name": entry.title},
            errors=errors,
        )
