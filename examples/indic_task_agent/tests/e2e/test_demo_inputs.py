"""The demo-input generator, run against the fake Bodhan API (the real run needs keys and costs about ₹4)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import httpx
import pytest
from mcp import Client

from bodhan_mcp.core.documents import pdf_page_count
from bodhan_mcp.server import build_server
from bodhan_mcp.settings import Settings
from tests.fakes.fake_bodhan import FakeBodhan

pytestmark = pytest.mark.anyio
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "make_demo_inputs.py"


async def test_demo_inputs_are_made_with_bodhan_tools_only(tmp_path: Path, env):
    spec = importlib.util.spec_from_file_location("make_demo_inputs", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    fake = FakeBodhan()
    work = tmp_path / "work"
    server = build_server(
        Settings.from_env(env | {"BODHAN_MCP_OUTPUT_DIR": str(work)}), transport=httpx.ASGITransport(app=fake.app)
    )
    async with Client(server) as client:
        made = await module.generate(client, tmp_path / "sample_data", work)
    names = {p.name for p in made}
    assert {
        "hindi_voice_note.wav",
        "clip5.wav",
        "scanned_chapter.pdf",
        "worksheet_photo.jpg",
        "short_talk.mp4",
    } <= names
    assert pdf_page_count(tmp_path / "sample_data" / "scanned_chapter.pdf") == 8
    assert fake.count("speak") >= 6 and fake.count("translate") >= 6  # every voice: Bodhan translation + Bodhan speech
