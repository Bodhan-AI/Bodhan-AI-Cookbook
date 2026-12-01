"""Smoke tests against the real Bodhan API and LLM: `pytest -m live` (about ₹0.5; skipped without keys).

One short call per model, chained the way the agent uses them, then one small agent run, so a change in the
live API's behaviour shows up here before it shows up in a demo.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from dotenv import dotenv_values
from mcp import Client
from PIL import Image, ImageDraw, ImageFont

from bodhan_agent.__main__ import run_agent
from bodhan_agent.config import BODHAN_KEYS, AgentConfig, _placeholder
from bodhan_mcp.server import build_server
from bodhan_mcp.settings import Settings

pytestmark = [pytest.mark.live, pytest.mark.anyio]
RECIPE = Path(__file__).resolve().parents[2]


@pytest.fixture
def live_env(tmp_path: Path) -> dict[str, str]:
    env = {k: v for k, v in dotenv_values(RECIPE / ".env").items() if v is not None} | dict(os.environ)
    missing = [k for k in BODHAN_KEYS if _placeholder(env.get(k, ""))]
    if missing:
        pytest.skip(f"set {', '.join(missing)} to run the live tests")
    return env | {"BODHAN_MCP_OUTPUT_DIR": str(tmp_path / "out"), "BODHAN_CACHE": "off"}


async def call(client: Client, tool: str, **arguments):
    result = await client.call_tool(tool, arguments)
    payload = json.loads(result.content[0].text)
    assert not result.is_error, payload
    return payload


async def test_each_model_once(live_env: dict[str, str], tmp_path: Path):
    note = tmp_path / "note.en.txt"
    note.write_text("The school will be closed on Monday for the festival.\n", encoding="utf-8")
    sign = tmp_path / "sign.png"
    img = Image.new("RGB", (1000, 240), "white")
    ImageDraw.Draw(img).text(
        (40, 90), "WATER TANK CLEANING ON SATURDAY", fill="black", font=ImageFont.load_default(size=44)
    )
    img.save(sign)
    async with Client(build_server(Settings.from_env(live_env))) as client:
        hindi = await call(client, "translate_text", target_language="hi", text_path=str(note))
        assert hindi["verification"]["status"] != "fail", hindi["verification"]
        speech = await call(client, "synthesize_speech", language="hi", text_path=hindi["translation_path"])
        assert speech["verification"]["status"] != "fail", speech["verification"]
        assert speech["duration_seconds"] > 1
        heard = await call(client, "transcribe_audio", path=speech["audio_path"])
        assert heard["language"]["code"] == "hi" and heard["char_count"] > 0
        ocr = await call(client, "ocr_document", path=str(sign))
        assert "SATURDAY" in Path(ocr["markdown_path"]).read_text(encoding="utf-8").upper()
    assert sum(p["cost_inr"] for p in (hindi, speech, heard, ocr)) < 1.0


async def test_agent_reads_a_note_aloud(live_env: dict[str, str], tmp_path: Path):
    if _placeholder(live_env.get("LLM_MODEL", "")):
        pytest.skip("set LLM_BASE_URL, LLM_MODEL and LLM_API_KEY to run the live agent test")
    note = tmp_path / "in" / "note.txt"
    note.parent.mkdir()
    note.write_text("Please store enough water for cooking on Friday evening.\n", encoding="utf-8")
    config = AgentConfig.from_env(
        live_env, task="Read this note aloud in Hindi.", files=(note,), out=tmp_path / "run", max_cost_inr=2.0
    )
    result = await run_agent(config)
    assert result["status"] == "success", (tmp_path / "run" / "result.md").read_text(encoding="utf-8")
    assert any(d["path"].endswith(".mp3") for d in result["deliverables"])
    assert result["cost"]["total_inr"] <= 2.0
