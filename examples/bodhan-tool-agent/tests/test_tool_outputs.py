"""Typed outputs: every tool declares an output schema and its real results (success and error) fit it.

Paid Bodhan calls are replaced by a fake client, so no API keys or network are needed.
"""

import json
import wave
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from fastmcp import Client

from bodhan_mcp import server
from bodhan_mcp.client import CallInfo
from bodhan_mcp.media_utils import SPEAK_MAX_CHARS, TRANSLATE_MAX_CHARS, pdf_to_images

TOOLS = [
    "inspect_media",
    "read_text_file",
    "transcribe_audio",
    "translate_text",
    "synthesize_speech",
    "extract_text_ocr",
    "build_srt",
    "write_artifact",
]


def _wav(path: Path, seconds: float = 1.0, rate: int = 16000) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return path


def _info(cost: float = 0.01) -> CallInfo:
    return CallInfo("fake", cost, "miss", 1, 0.0)


class FakeClient:
    """Stands in for BodhanClient; records what it was asked to do."""

    def __init__(self, wav_bytes: bytes, ocr_complete: bool = True):
        self.wav_bytes = wav_bytes
        self.ocr_complete = ocr_complete
        self.translate_inputs: list[str] = []
        self.speak_inputs: list[str] = []
        self.ocr_calls = 0
        self.transcribe_calls = 0

    async def transcribe(self, wav, seconds, language=None):
        self.transcribe_calls += 1
        return {"text": f"words {self.transcribe_calls}", "seconds": seconds}, _info()

    async def translate(self, text, src, tgt, **_):
        self.translate_inputs.append(text)
        return {"translation": f"T:{text[:20]}", "truncated": False, "completion_tokens": 7}, _info()

    async def speak(self, text, voice, lang, style=None):
        self.speak_inputs.append(text)
        return self.wav_bytes, _info()

    async def ocr(self, image, mime="image/png", **_):
        self.ocr_calls += 1
        return {"text": f"| a | b |\n|---|---|\n| page {self.ocr_calls} | x |", "complete": self.ocr_complete}, _info(0.2)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    wav = _wav(tmp_path / "tone.wav")
    client = FakeClient(wav.read_bytes())
    monkeypatch.setattr(server, "_client", client)
    return client


def _schema_of(tools, name: str) -> dict[str, Any]:
    return next(t.output_schema for t in tools if t.name == name)


async def _call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    async with Client(server.mcp) as client:
        res = await client.call_tool(name, args, raise_on_error=False)
        tools = await client.list_tools()
    data = res.structured_content
    assert isinstance(data, dict), f"{name} returned {data!r}"
    jsonschema.validate(data, _schema_of(tools, name))  # the result must fit the declared schema
    return data


async def test_every_tool_declares_an_output_schema_with_ok_flag():
    async with Client(server.mcp) as client:
        tools = await client.list_tools()
    assert sorted(t.name for t in tools) == sorted(TOOLS)
    for t in tools:
        assert t.output_schema, f"{t.name} has no output schema"
        assert "ok" in t.output_schema["properties"], f"{t.name} schema lacks 'ok'"
        assert t.description and len(t.description) > 80, f"{t.name} description is too thin"


async def test_inspect_and_read_and_write_and_srt_results_fit_schema(tmp_path):
    txt = tmp_path / "in.txt"
    txt.write_text("hello world", encoding="utf-8")
    info = await _call("inspect_media", {"file_path": str(txt)})
    assert info["ok"] and info["file"]["kind"] == "text"
    read = await _call("read_text_file", {"file_path": str(txt)})
    assert read["ok"] and read["text"] == "hello world" and read["truncated"] is False
    art = await _call("write_artifact", {"filename": "a.txt", "content": "x", "output_dir": str(tmp_path / "o")})
    assert art["ok"] and Path(art["path"]).read_text() == "x"
    segs = [{"start": 0, "end": 2.5, "text": "one"}, {"start": 2.5, "end": 5, "text": "two"}]
    srt = await _call("build_srt", {"output_path": str(tmp_path / "s.srt"), "segments": segs})
    assert srt["ok"] and srt["cues"] == 2
    assert "00:00:02,500 --> 00:00:05,000" in Path(srt["path"]).read_text()


async def test_transcribe_cuts_long_audio_into_windows_of_at_most_30s(tmp_path, fake):
    long_wav = _wav(tmp_path / "long.wav", seconds=70)
    out = await _call("transcribe_audio", {"file_path": str(long_wav), "language": "hi"})
    assert out["ok"] and out["chunks"] == 3 and fake.transcribe_calls == 3
    assert all(s["duration_s"] <= 30 for s in out["segments"])
    assert out["text"] == "words 1 words 2 words 3"


async def test_translate_splits_long_text_within_the_limit(fake):
    sentence = "This is a sentence of moderate length. "
    long_text = sentence * 120  # about 4,500 characters
    out = await _call("translate_text", {"source_lang": "en", "target_lang": "ta", "text": long_text})
    assert out["ok"] and out["chunks"] >= 3
    assert all(len(piece) <= TRANSLATE_MAX_CHARS for piece in fake.translate_inputs)
    assert out["chunks"] == len(out["details"]) == len(fake.translate_inputs)
    assert out["cost_inr"] == pytest.approx(0.01 * out["chunks"])


async def test_speech_splits_long_text_and_merges_one_file(tmp_path, fake):
    long_text = "यह एक वाक्य है। " * 80  # well over 400 characters
    dest = tmp_path / "speech.wav"
    out = await _call(
        "synthesize_speech", {"language": "hi", "text": long_text, "voice_gender": "male", "output_path": str(dest)}
    )
    assert out["ok"] and out["voice"] == "Amit" and out["chunks"] >= 3
    assert all(len(piece) <= SPEAK_MAX_CHARS for piece in fake.speak_inputs)
    assert Path(out["output_path"]).is_file() and Path(out["output_path"]).stat().st_size > 0


async def test_multi_page_pdf_is_ocrd_page_by_page(tmp_path, fake):
    import fitz

    pdf = tmp_path / "doc.pdf"
    doc = fitz.open()
    for i in range(3):
        doc.new_page().insert_text((72, 72), f"page {i + 1}")
    doc.save(str(pdf))
    doc.close()

    assert len(pdf_to_images(pdf, output_dir=tmp_path / "pages")) == 3  # renders every page

    out = await _call("extract_text_ocr", {"file_path": str(pdf), "output_file": str(tmp_path / "ocr.md")})
    assert out["ok"] and out["pages"] == 3 and fake.ocr_calls == 3
    assert [d["page"] for d in out["details"]] == [1, 2, 3]
    assert all(d["complete"] for d in out["details"])
    assert out["text"].index("page 1") < out["text"].index("page 2") < out["text"].index("page 3")
    assert "| a | b |" in Path(out["output_file"]).read_text()  # table kept as Markdown


async def test_truncated_ocr_page_is_reported(tmp_path, fake):
    from PIL import Image

    img = tmp_path / "p.png"
    Image.new("RGB", (50, 50), "white").save(img)
    fake.ocr_complete = False
    out = await _call("extract_text_ocr", {"file_path": str(img)})
    assert out["ok"] and out["details"][0]["complete"] is False


async def test_error_results_fit_the_schema_too(tmp_path):
    out = await _call("translate_text", {"source_lang": "en", "target_lang": "fr", "text": "hi"})
    assert out["ok"] is False and out["error"]["code"] == "unsupported_language"
    assert "hint" in out["error"] and json.dumps(out)  # actionable and serialisable