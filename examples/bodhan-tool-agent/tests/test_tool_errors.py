"""Every MCP tool must return a structured {ok: false, error: {...}} on bad input, never None or a crash."""

import pytest
from fastmcp import Client

from bodhan_mcp.server import mcp

BAD_CALLS = [
    ("inspect_media", {"file_path": "/no/such/file.wav"}, "file_not_found"),
    ("read_text_file", {"file_path": "/no/such/file.txt"}, "file_not_found"),
    ("transcribe_audio", {"file_path": "/no/such/file.wav"}, "file_not_found"),
    ("transcribe_audio", {"file_path": "/no/such/file.wav", "language": "xx"}, "unsupported_language"),
    ("translate_text", {"source_lang": "en", "target_lang": "fr", "text": "hi"}, "unsupported_language"),
    ("translate_text", {"source_lang": "en", "target_lang": "ta", "text": "   "}, "invalid_argument"),
    ("synthesize_speech", {"language": "xx", "text": "hi"}, "unsupported_language"),
    ("synthesize_speech", {"language": "ta", "text": "hi", "voice_gender": "robot"}, "invalid_argument"),
    ("synthesize_speech", {"language": "ta", "text": ""}, "invalid_argument"),
    ("extract_text_ocr", {"file_path": "/no/such/file.png"}, "file_not_found"),
    ("build_srt", {"output_path": "/tmp/x.srt"}, "invalid_argument"),
    ("write_artifact", {"filename": "../evil.txt", "content": "a"}, "invalid_argument"),
]


@pytest.mark.parametrize("tool,args,code", BAD_CALLS)
async def test_bad_input_returns_structured_error(tool, args, code, monkeypatch):
    for k in ("BODHAN_TRANSCRIBE_KEY", "BODHAN_TRANSLATE_KEY", "BODHAN_SPEAK_KEY", "BODHAN_OCR_KEY"):
        monkeypatch.setenv(k, "test-key")
    async with Client(mcp) as client:
        res = await client.call_tool(tool, args, raise_on_error=False)
    data = res.structured_content or res.data
    assert isinstance(data, dict), f"{tool} returned {data!r}"
    assert data["ok"] is False
    assert data["error"]["code"] == code
    assert "message" in data["error"]