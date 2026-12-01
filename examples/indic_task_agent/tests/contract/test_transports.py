"""The server as a real stdio subprocess (what Claude Desktop, Inspector or the agent launch), and HTTP auth."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from bodhan_agent.toolbox import PLANNER_TOOLS, Toolbox, stdio_server
from bodhan_mcp.__main__ import BearerAuth
from bodhan_mcp.server import build_server
from bodhan_mcp.settings import Settings
from tests.fakes.fake_bodhan import speech_like_wav

pytestmark = pytest.mark.anyio


async def test_stdio_subprocess_serves_tools(tmp_path: Path):
    audio = tmp_path / "clip.wav"
    speech_like_wav(audio, [(2.5, 220)])
    env = {
        "BODHAN_MCP_OUTPUT_DIR": str(tmp_path / "out"),
        "BODHAN_CACHE": "off",
        "BODHAN_MCP_LOG_FILE": str(tmp_path / "server.log"),
    }
    toolbox = Toolbox(stdio_server(env, cwd=tmp_path))  # no .env there, so a developer's real keys stay out
    await toolbox.start()
    try:
        assert set(PLANNER_TOOLS) <= set(toolbox.tools)
        is_error, caps = await toolbox.call("list_capabilities", {}, 30)
        assert not is_error and caps["keys_configured"] == dict.fromkeys(caps["keys_configured"], False)
        is_error, info = await toolbox.call("inspect_media", {"path": str(audio)}, 60)
        assert not is_error and info["files"][0]["duration_seconds"] == pytest.approx(3.2, abs=0.1)
        is_error, payload = await toolbox.call("translate_text", {"target_language": "hi", "text": "Hello"}, 30)
        assert is_error and payload["error"]["code"] == "AUTH_MISSING"  # structured, and the server keeps running
        is_error, _ = await toolbox.call("list_capabilities", {}, 30)
        assert not is_error
    finally:
        await toolbox.aclose()


async def test_http_transport_requires_the_bearer_token():
    inner = build_server(Settings.from_env({})).streamable_http_app()
    app = BearerAuth(inner, "s3cret")
    async with (
        inner.router.lifespan_context(inner),  # uvicorn runs this in production
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        denied = await client.post("/mcp", json={})
        assert denied.status_code == 401
        wrong = await client.post("/mcp", json={}, headers={"Authorization": "Bearer guess"})
        assert wrong.status_code == 401
        allowed = await client.post("/mcp", json={}, headers={"Authorization": "Bearer s3cret"})
        assert allowed.status_code != 401
