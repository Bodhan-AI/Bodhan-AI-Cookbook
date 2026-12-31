"""write_artifact tool behaviour (no network)."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from bodhan_mcp import server as S


async def _call_write(filename: str, content: str, output_dir: str):
    tool = S.write_artifact
    # FastMCP 4 may expose .fn / .run; the decorator usually leaves a callable.
    if callable(tool) and inspect.iscoroutinefunction(tool):
        return await tool(filename, content, output_dir)
    if hasattr(tool, "fn") and inspect.iscoroutinefunction(tool.fn):
        return await tool.fn(filename, content, output_dir)
    if hasattr(tool, "run"):
        result = await tool.run({"filename": filename, "content": content, "output_dir": output_dir})
        return getattr(result, "data", result)
    pytest.skip("Cannot unwrap FastMCP tool callable")


@pytest.mark.asyncio
async def test_write_artifact_ok(tmp_path: Path):
    result = await _call_write("note.md", "hello", str(tmp_path))
    assert result["ok"] is True
    path = Path(result["path"])
    assert path.is_file()
    assert path.read_text(encoding="utf-8") == "hello"


@pytest.mark.asyncio
async def test_write_artifact_rejects_path_traversal(tmp_path: Path):
    result = await _call_write("../secret.txt", "x", str(tmp_path))
    assert result["ok"] is False
    assert result["error"]["code"] == "invalid_argument"
