"""Small async client for the Kiek HTTP API on the Pi."""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any

import aiohttp


class KiekError(Exception):
    """Kiek can't be reached or refused the request."""


class KiekAuthError(KiekError):
    """Wrong or missing password."""


class KiekClient:
    def __init__(self, session: aiohttp.ClientSession, host: str, port: int, token: str = "") -> None:
        self._session = session
        self.base = f"http://{host}:{port}"
        self._token = token or ""

    async def _request(self, method: str, path: str, payload: dict | None = None, timeout: float = 12) -> Any:
        headers = {"X-Kiek-Token": self._token} if self._token else {}
        try:
            async with self._session.request(
                method, self.base + path, json=payload, headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status == 401:
                    raise KiekAuthError("Wrong password")
                data = await resp.json(content_type=None)
                if resp.status >= 400:
                    raise KiekError((data or {}).get("error") or f"HTTP {resp.status}")
                return data
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise KiekError(f"Can't reach Kiek: {err}") from err

    # reads
    async def info(self) -> dict:
        return await self._request("GET", "/api/info")

    async def status(self) -> dict:
        return await self._request("GET", "/api/status")

    async def apps(self) -> list[dict]:
        return await self._request("GET", "/apps.json")

    async def history(self) -> list[dict]:
        return (await self._request("GET", "/api/history")).get("items", [])

    @contextlib.asynccontextmanager
    async def events(self) -> AsyncIterator[aiohttp.ClientResponse]:
        """Opens the live event stream (Server-Sent Events). The Pi sends a
        keep-alive every 15 s, so a silent minute means the connection is gone."""
        headers = {"Accept": "text/event-stream"}
        if self._token:
            headers["X-Kiek-Token"] = self._token
        try:
            async with self._session.get(
                self.base + "/api/events", headers=headers,
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=60),
            ) as resp:
                if resp.status == 401:
                    raise KiekAuthError("Wrong password")
                if resp.status != 200:
                    raise KiekError(f"No event stream (HTTP {resp.status})")
                yield resp
        except aiohttp.ClientError as err:
            raise KiekError(f"Can't reach Kiek: {err}") from err

    # actions
    async def cast(self, url: str, mode: str = "now") -> dict:
        return await self._request("POST", "/api/cast", {"url": url, "mode": mode})

    async def control(self, action: str, value: Any = None) -> dict:
        return await self._request("POST", "/api/control", {"action": action, "value": value})

    async def key(self, key: str) -> dict:
        return await self._request("POST", "/api/key", {"key": key})

    async def open_app(self, name: str) -> dict:
        return await self._request("POST", "/api/app", {"name": name})

    async def open_url(self, url: str) -> dict:
        return await self._request("POST", "/api/browser", {"url": url})

    async def home(self) -> dict:
        return await self._request("POST", "/api/home", {})

    async def youtube(self, query: str, mode: str = "now") -> dict:
        return await self._request("POST", "/api/youtube", {"query": query, "mode": mode})

    async def youtube_results(self, query: str, limit: int = 10) -> list[dict]:
        """YouTube search results without playing anything (yt-dlp on the Pi can take a while)."""
        data = await self._request("POST", "/api/youtube/search", {"query": query, "limit": limit}, timeout=40)
        return data.get("results", [])

    async def play_history(self, index: int) -> dict:
        return await self._request("POST", "/api/history/play", {"index": index})

    async def type_text(self, text: str, enter: bool = False) -> None:
        await self._request("POST", "/api/input", {"type": "text", "text": text})
        if enter:
            await self._request("POST", "/api/input", {"type": "key", "key": "enter"})

    async def tv_power(self, action: str) -> dict:
        """HDMI-CEC: action is on, off or status."""
        return await self._request("POST", "/api/tv_power", {"action": action})

    async def update_status(self) -> dict:
        return await self._request("GET", "/api/update")

    async def check_update(self, check_only: bool = False) -> dict:
        """Starts an update on the Pi; check_only only looks for a new version."""
        return await self._request("POST", "/api/update", {"check_only": True} if check_only else {})

    async def sleep_timer(self, minutes: float) -> dict:
        return await self._request("POST", "/api/sleep", {"minutes": minutes})
