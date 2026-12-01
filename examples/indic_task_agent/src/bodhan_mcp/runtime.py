"""Everything a tool needs at call time, built once per server process."""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from .core.cache import ResultCache
from .core.capabilities import Capabilities
from .core.client import BodhanClient
from .core.media import find_ffmpeg
from .core.paths import PathPolicy
from .settings import Settings


@dataclass
class Runtime:
    settings: Settings
    caps: Capabilities
    cache: ResultCache
    client: BodhanClient
    paths: PathPolicy
    _ffmpeg: str | None = field(default=None, repr=False)

    @classmethod
    def create(cls, settings: Settings | None = None, transport: httpx.AsyncBaseTransport | None = None) -> Runtime:
        settings = settings or Settings.from_env()
        cache = ResultCache(settings.cache_dir)
        return cls(
            settings=settings,
            caps=Capabilities.load(),
            cache=cache,
            client=BodhanClient(settings, cache, transport=transport),
            paths=PathPolicy(settings),
        )

    @property
    def ffmpeg(self) -> str:
        if self._ffmpeg is None:
            self._ffmpeg = find_ffmpeg(self.settings.ffmpeg)
        return self._ffmpeg

    async def aclose(self) -> None:
        await self.client.aclose()
