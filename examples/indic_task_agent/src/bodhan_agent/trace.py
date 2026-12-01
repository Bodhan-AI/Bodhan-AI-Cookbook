"""Append-only JSONL trace of a run: every LLM turn, tool call (as sent), result, guard and gate decision."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class Trace:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._file = path.open("w", encoding="utf-8")
        self._seq = 0
        self._t0 = time.monotonic()

    def event(self, kind: str, **data: Any) -> None:
        self._seq += 1
        record = {"seq": self._seq, "t": round(time.monotonic() - self._t0, 3), "type": kind, **data}
        self._file.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        self._file.flush()

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self._t0

    def close(self) -> None:
        self._file.close()


def read_trace(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
