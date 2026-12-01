"""What the planner may see of a tool result: metadata only, never text from files, audio or images.

The planner decides what to call next; content from inputs (which may carry injected instructions) and
Indian-language text never enter its context. It passes file paths between tools instead.
"""

from __future__ import annotations

from typing import Any

from bodhan_mcp.core.injection import scan, suspicious
from bodhan_mcp.core.langid import contains_indian_script

CONTENT_KEYS = {"text", "preview", "transcript", "source_text", "spoken_text", "markdown", "content"}
MAX_STRING = 600


def _is_path_key(key: str) -> bool:
    return key in {"path", "paths", "name", "source", "source_path"} or key.endswith(("_path", "_paths"))


def planner_view(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k in CONTENT_KEYS and isinstance(v, str):
                out[k] = f"[withheld: {len(v)} characters of content; pass the file path instead]" if v else ""
            else:
                out[k] = planner_view(v, k)
        return out
    if isinstance(value, list):
        return [planner_view(v, key) for v in value]
    if isinstance(value, str) and not _is_path_key(key):
        if contains_indian_script(value):
            return "[Indian-language text withheld]"
        if suspicious(scan(value)):  # defence in depth: content that slipped into a message or warning
            return "[instruction-like text withheld]"
        if len(value) > MAX_STRING:
            return value[:MAX_STRING] + " [truncated]"
    return value
