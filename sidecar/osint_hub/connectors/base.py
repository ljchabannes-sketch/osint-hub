from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod

import httpx

from .. import __version__
from ..models import ConnectorMeta, Item

USER_AGENT = f"OSINT-Hub/{__version__} (+https://github.com/ljchabannes-sketch/osint-hub)"


class RateLimiter:
    def __init__(self, per_sec: float):
        self.interval = 1.0 / per_sec
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last + self.interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


class Connector(ABC):
    meta: ConnectorMeta

    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(timeout=20, headers={"User-Agent": USER_AGENT},
                                                  follow_redirects=True)
        self.limiter = RateLimiter(self.meta.rate_limit_per_sec)
        self.status = {"ok": None, "last_error": None, "calls": 0}

    async def _get(self, url: str, **kw) -> httpx.Response:
        await self.limiter.wait()
        self.status["calls"] += 1
        r = await self.client.get(url, **kw)
        r.raise_for_status()
        return r

    async def _post(self, url: str, **kw) -> httpx.Response:
        await self.limiter.wait()
        self.status["calls"] += 1
        r = await self.client.post(url, **kw)
        r.raise_for_status()
        return r

    async def connect(self) -> bool:
        """Vérifie que la source répond. Par défaut : une recherche minimale."""
        try:
            await self.search_live("test", limit=1)
            self.status["ok"] = True
        except Exception as e:  # noqa: BLE001
            self.status.update(ok=False, last_error=str(e))
        return bool(self.status["ok"])

    @abstractmethod
    async def search_live(self, query: str, limit: int = 20) -> list[Item]: ...

    async def sync_incremental(self, since: str | None = None) -> list[Item]:
        """Synchro incrémentale (phase 2). Par défaut : rien à synchroniser."""
        return []

    async def get_item(self, source_id: str) -> Item | None:
        return None
