"""Shared fixtures: a fake Bodhan API, settings pointing at it, and an in-process MCP client."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from mcp import Client

from bodhan_mcp.server import build_server
from bodhan_mcp.settings import Settings
from tests.fakes.fake_bodhan import FakeBodhan


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def fake() -> FakeBodhan:
    return FakeBodhan()


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    return {
        "BODHAN_TRANSCRIBE_KEY": "test-transcribe",
        "BODHAN_TRANSLATE_KEY": "test-translate",
        "BODHAN_SPEAK_KEY": "test-speak",
        "BODHAN_OCR_KEY": "test-ocr",
        "BODHAN_BASE_URL": "http://fake-bodhan",
        "BODHAN_CACHE_DIR": str(tmp_path / "cache"),
        "BODHAN_MCP_OUTPUT_DIR": str(tmp_path / "out"),
        "BODHAN_MAX_ATTEMPTS": "3",
    }


@pytest.fixture
def settings(env: dict[str, str]) -> Settings:
    return Settings.from_env(env)


@pytest.fixture
def server(settings: Settings, fake: FakeBodhan):
    return build_server(settings, transport=httpx.ASGITransport(app=fake.app))


@pytest.fixture
async def mcp(server):
    async with Client(server) as client:
        yield client


async def call(client: Client, tool: str, **arguments) -> tuple[bool, dict]:
    """Call a tool; returns (is_error, parsed JSON payload)."""
    result = await client.call_tool(tool, arguments)
    text = result.content[0].text if result.content else "{}"
    return bool(result.is_error), json.loads(text)
