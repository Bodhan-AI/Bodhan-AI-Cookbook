"""Content-addressed result cache with single-flight de-duplication.

Keys are sha256 digests of (model, parameters, input bytes). Concurrent callers
asking for the same key share one in-flight upstream request; finished results
live in a bounded in-memory LRU and, unless disabled, on disk. Re-running a
task therefore repeats no paid call, and within a run the same input is never
sent to the same model twice.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import tempfile
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from pathlib import Path

from ..errors import ErrorCode, ToolFailure

log = logging.getLogger(__name__)


class ResultCache:
    def __init__(self, root: Path | None, max_memory_bytes: int = 256 * 1024 * 1024) -> None:
        self.root = root
        self.max_memory_bytes = max_memory_bytes
        self._memory: OrderedDict[str, bytes] = OrderedDict()
        self._memory_bytes = 0
        self._inflight: dict[str, asyncio.Future[bytes]] = {}
        self.hits = 0
        self.misses = 0
        self.shared = 0  # callers that joined an in-flight request instead of sending their own
        if root is not None:
            try:
                root.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                log.warning("Result cache disabled: cannot create %s (%s)", root, exc)
                self.root = None

    def _path(self, key: str) -> Path:
        assert self.root is not None
        return self.root / key[:2] / f"{key}.bin"

    def _remember(self, key: str, value: bytes) -> None:
        if len(value) > self.max_memory_bytes // 4:
            return
        self._memory[key] = value
        self._memory.move_to_end(key)
        self._memory_bytes += len(value)
        while self._memory_bytes > self.max_memory_bytes and self._memory:
            _, dropped = self._memory.popitem(last=False)
            self._memory_bytes -= len(dropped)

    def _read_disk(self, key: str) -> bytes | None:
        if self.root is None:
            return None
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            log.warning("Cache read failed for %s: %s", key[:12], exc)
            return None

    def _write_disk(self, key: str, value: bytes) -> None:
        if self.root is None:
            return
        path = self._path(key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
            with os.fdopen(fd, "wb") as fh:
                fh.write(value)
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("Cache write failed for %s: %s", key[:12], exc)
            with contextlib.suppress(Exception):
                os.unlink(tmp)

    async def get_or_compute(self, key: str, compute: Callable[[], Awaitable[bytes]]) -> tuple[bytes, bool]:
        """Return (value, was_cached). `compute` runs at most once per key at a time, and only on a miss."""
        if key in self._memory:
            self._memory.move_to_end(key)
            self.hits += 1
            return self._memory[key], True
        if key in self._inflight:
            self.shared += 1
            return await asyncio.shield(self._inflight[key]), True
        value = self._read_disk(key)
        if value is not None:
            self.hits += 1
            self._remember(key, value)
            return value, True

        future: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        future.add_done_callback(lambda f: f.cancelled() or f.exception())  # never "exception never retrieved"
        self._inflight[key] = future
        self.misses += 1
        try:
            value = await compute()
        except BaseException as exc:
            if isinstance(exc, asyncio.CancelledError):
                future.set_exception(ToolFailure(ErrorCode.UPSTREAM_TIMEOUT, "The shared request was cancelled."))
            else:
                future.set_exception(exc)
            raise
        else:
            future.set_result(value)
            self._remember(key, value)
            self._write_disk(key, value)
            return value, False
        finally:
            self._inflight.pop(key, None)

    def stats(self) -> dict[str, int | bool]:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "shared_in_flight": self.shared,
            "disk": self.root is not None,
        }
