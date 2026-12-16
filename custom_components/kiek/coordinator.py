"""Keeps Home Assistant up to date with what's on the TV.

The Pi pushes changes over /api/events (Server-Sent Events). While that stream
is connected, a slow poll is only a safety net. If the stream is down (or the
Pi runs an older Kiek without it), the coordinator polls quickly instead.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import KiekAuthError, KiekClient, KiekError
from .const import DOMAIN, PUSH_SCAN_INTERVAL, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)
APPS_REFRESH = 300  # seconds: safety net; the event stream pushes app changes

BACKOFF_MAX = 60  # seconds between reconnect attempts, at most


class KiekCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: KiekClient, info: dict) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=SCAN_INTERVAL, config_entry=entry)
        self.client = client
        self.info = info
        self.apps: list[dict] = []
        self._apps_at = 0.0
        self._stream_task: asyncio.Task | None = None
        self._got_event = False

    async def _async_update_data(self) -> dict:
        try:
            status = await self.client.status()
        except KiekAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except KiekError as err:
            raise UpdateFailed(str(err)) from err
        if not self.apps or time.monotonic() - self._apps_at > APPS_REFRESH:
            await self.async_refresh_apps()
        return status

    async def async_refresh_apps(self) -> None:
        """Re-read the app list (built-in apps plus the ones added on the TV)."""
        try:
            apps = await self.client.apps()
        except KiekError:
            return
        if isinstance(apps, list):
            self.apps = apps
            self._apps_at = time.monotonic()

    # ------------------------------------------------------------ push
    def start_stream(self) -> None:
        if self._stream_task is None:
            self._stream_task = self.config_entry.async_create_background_task(
                self.hass, self._stream_loop(), f"{DOMAIN} events {self.client.base}"
            )

    async def stop_stream(self) -> None:
        task, self._stream_task = self._stream_task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def _set_live(self, live: bool) -> None:
        self.update_interval = PUSH_SCAN_INTERVAL if live else SCAN_INTERVAL

    async def _stream_loop(self) -> None:
        delay = 1
        while True:
            self._got_event = False
            try:
                await self._listen()
            except asyncio.CancelledError:
                raise
            except KiekAuthError:
                delay = BACKOFF_MAX  # the polling refresh reports the wrong password
            except KiekError as err:
                _LOGGER.debug("Kiek event stream unavailable: %s", err)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
                _LOGGER.debug("Kiek event stream dropped: %s", err)
            except Exception:  # noqa: BLE001 - keep listening whatever happens
                _LOGGER.exception("Unexpected error in the Kiek event stream")
            if self._got_event:
                delay = 1  # a working stream ended (Pi restart, update): reconnect soon
            was_live = self.update_interval == PUSH_SCAN_INTERVAL
            self._set_live(False)
            if was_live:  # pick up fast polling now instead of after the slow interval
                await self.async_request_refresh()
            await asyncio.sleep(delay)
            delay = min(delay * 2, BACKOFF_MAX)

    async def _listen(self) -> None:
        async with self.client.events() as resp:
            buf = b""
            event, data = "message", []
            async for chunk in resp.content.iter_any():
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    line = raw.rstrip(b"\r").decode("utf-8", "replace")
                    if line == "":  # end of one event
                        if data:
                            self._on_event(event, "\n".join(data))
                        event, data = "message", []
                    elif line.startswith(":"):
                        continue  # keep-alive
                    else:
                        field, _, value = line.partition(":")
                        value = value.removeprefix(" ")
                        if field == "event":
                            event = value
                        elif field == "data":
                            data.append(value)

    def _on_event(self, event: str, data: str) -> None:
        if event == "apps":  # an app was added or removed (share menu, remote, ...)
            try:
                apps = json.loads(data).get("items")
            except (ValueError, AttributeError):
                return
            if isinstance(apps, list):
                changed = apps != self.apps
                self.apps = apps
                self._apps_at = time.monotonic()
                if changed and self.data is not None:
                    self.async_update_listeners()  # new source list right away
            return
        if event != "status":
            return  # the recent list is fetched when you open the media browser
        try:
            status = json.loads(data)
        except ValueError:
            return
        if not isinstance(status, dict):
            return
        self._got_event = True
        self._set_live(True)
        self.async_set_updated_data(status)
