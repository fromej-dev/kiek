"""Small async client for the Local.Cast HTTP API on the Pi."""
from __future__ import annotations

import asyncio
from typing import Any

import aiohttp


class LocalCastError(Exception):
    """Local.Cast can't be reached or refused the request."""


class LocalCastAuthError(LocalCastError):
    """Wrong or missing password."""


class LocalCastClient:
    def __init__(self, session: aiohttp.ClientSession, host: str, port: int, token: str = "") -> None:
        self._session = session
        self.base = f"http://{host}:{port}"
        self._token = token or ""

    async def _request(self, method: str, path: str, payload: dict | None = None) -> Any:
        headers = {"X-LocalCast-Token": self._token} if self._token else {}
        try:
            async with self._session.request(
                method, self.base + path, json=payload, headers=headers,
                timeout=aiohttp.ClientTimeout(total=12),
            ) as resp:
                if resp.status == 401:
                    raise LocalCastAuthError("Wrong password")
                data = await resp.json(content_type=None)
                if resp.status >= 400:
                    raise LocalCastError((data or {}).get("error") or f"HTTP {resp.status}")
                return data
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise LocalCastError(f"Can't reach Local.Cast: {err}") from err

    # reads
    async def info(self) -> dict:
        return await self._request("GET", "/api/info")

    async def status(self) -> dict:
        return await self._request("GET", "/api/status")

    async def apps(self) -> list[dict]:
        return await self._request("GET", "/apps.json")

    async def history(self) -> list[dict]:
        return (await self._request("GET", "/api/history")).get("items", [])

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

    async def play_history(self, index: int) -> dict:
        return await self._request("POST", "/api/history/play", {"index": index})

    async def type_text(self, text: str, enter: bool = False) -> None:
        await self._request("POST", "/api/input", {"type": "text", "text": text})
        if enter:
            await self._request("POST", "/api/input", {"type": "key", "key": "enter"})

    async def check_update(self) -> dict:
        return await self._request("POST", "/api/update", {})
