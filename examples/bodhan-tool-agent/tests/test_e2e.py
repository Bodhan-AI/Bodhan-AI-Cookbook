"""Chunking unit tests and end-to-end agent tests.

No Bodhan API keys or real LLM are needed: the LLM is scripted and paid Bodhan tools are faked.
One test talks to the REAL `python -m bodhan_mcp` stdio server using only its free tools.
"""

from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bodhan_agent.agent import _mcp_tools_to_openai, run_agent, verify_translation
from bodhan_mcp.client import BodhanError
from bodhan_mcp.media_utils import (
    chunk_audio,
    expand_input_paths,
    ffmpeg_bin,
    merge_audio_files,
    probe_media,
)

TAMIL = "சென்னைக்கு உங்களை வரவேற்கிறேன்! இன்று நான் உங்களுக்கு எப்படி உதவ முடியும்?"


# ----------------------------------------------------------------------------- helpers


def _require_ffmpeg() -> None:
    try:
        ffmpeg_bin()
    except BodhanError:
        pytest.skip("ffmpeg not available")


def make_wav(path: Path, seconds: float, rate: int = 16000, freq: float = 440.0) -> Path:
    n = int(seconds * rate)
    frames = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate))) for i in range(n))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return path


class FakeSession:
    """Stands in for an MCP ClientSession. `handlers` map tool name -> fn(args) -> dict."""

    def __init__(self, handlers: dict[str, Any]) -> None:
        self.handlers = handlers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self):
        schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        tools = [SimpleNamespace(name=n, description=f"{n} tool", input_schema=schema) for n in self.handlers]
        return SimpleNamespace(tools=tools)

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None):
        args = arguments or {}
        self.calls.append((name, args))
        out = self.handlers[name](args)
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(out, ensure_ascii=False))], is_error=False)

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]


def tool_call(call_id: str, name: str, args: dict[str, Any]):
    return SimpleNamespace(
        id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False))
    )


def llm_message(content: str = "", calls: list[Any] | None = None):
    msg = SimpleNamespace(content=content, tool_calls=calls or [], reasoning=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


class FakeLLM:
    """Returns scripted messages and remembers the tools it was offered."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.tools_seen: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs: Any):
        self.tools_seen = kwargs.get("tools") or []
        return self.script.pop(0)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_trace(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ----------------------------------------------------------------------------- chunking unit tests


def test_chunk_audio_splits_long_file_into_windows_of_at_most_30s(tmp_path: Path) -> None:
    _require_ffmpeg()
    src = make_wav(tmp_path / "long.wav", 70)
    chunks = chunk_audio(src, output_dir=tmp_path / "chunks")
    assert len(chunks) == 3
    assert all(c.duration <= 30.0 for c in chunks)
    assert chunks[0].start == 0.0
    assert all(abs(a.end - b.start) < 1e-6 for a, b in zip(chunks, chunks[1:]))
    assert abs(chunks[-1].end - 70.0) < 0.2
    for c in chunks:  # the files on disk respect the window too
        assert (probe_media(c.path)["duration_s"] or 0) <= 30.0 + 0.1


def test_chunk_audio_short_file_is_a_single_chunk(tmp_path: Path) -> None:
    _require_ffmpeg()
    chunks = chunk_audio(make_wav(tmp_path / "short.wav", 5), output_dir=tmp_path / "c")
    assert len(chunks) == 1 and abs(chunks[0].duration - 5.0) < 0.2


def test_chunk_audio_missing_file_gives_actionable_error(tmp_path: Path) -> None:
    with pytest.raises(BodhanError) as err:
        chunk_audio(tmp_path / "nope.wav")
    assert err.value.code == "file_not_found"


def test_expand_input_paths_walks_folders_and_reports_missing(tmp_path: Path) -> None:
    (tmp_path / "in" / "sub").mkdir(parents=True)
    (tmp_path / "in" / "a.txt").write_text("a")
    (tmp_path / "in" / "sub" / "b.wav").write_text("b")
    (tmp_path / "in" / ".DS_Store").write_text("junk")
    files, missing, notes = expand_input_paths([str(tmp_path / "in"), str(tmp_path / "in" / "a.txt"), "ghost.mp3"])
    assert [f.name for f in files] == ["a.txt", "b.wav"]  # sorted, de-duplicated, hidden file skipped
    assert missing == ["ghost.mp3"]
    assert any("Expanded folder" in n for n in notes)


@pytest.mark.parametrize("name", ["out.mp3", "out.wav"])
def test_merged_audio_content_matches_its_extension(tmp_path: Path, name: str) -> None:
    _require_ffmpeg()
    a, b = make_wav(tmp_path / "a.wav", 1), make_wav(tmp_path / "b.wav", 1)
    for parts in ([a], [a, b]):
        out = merge_audio_files(parts, tmp_path / name)
        head = out.read_bytes()[:4]
        if out.suffix == ".mp3":
            assert head[:3] == b"ID3" or head[0] == 0xFF
        else:
            assert head == b"RIFF"


def test_tool_schemas_reach_the_llm_for_both_mcp_attribute_styles() -> None:
    schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
    new_style = SimpleNamespace(name="a", description="d", input_schema=schema)
    old_style = SimpleNamespace(name="b", description="d", inputSchema=schema)
    out = _mcp_tools_to_openai([new_style, old_style])
    assert all(t["function"]["parameters"] == schema for t in out)


def test_verify_translation_flags_truncation() -> None:
    args = {"text": "Hello world.", "source_lang": "en", "target_lang": "ta"}
    out = {"translation": TAMIL, "chunks": 1, "details": [{"index": 0, "truncated": True}]}
    statuses = {check: status for check, status, _ in verify_translation(args, out)}
    assert statuses["complete (not truncated)"] == "fail"


# ----------------------------------------------------------------------------- end-to-end


async def test_e2e_real_stdio_server_with_folder_input_and_free_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "inputs"
    folder.mkdir()
    (folder / "note.txt").write_text("hello", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    note = str((folder / "note.txt").resolve())
    llm = FakeLLM(
        [
            llm_message("PLAN: inspect the input first.", [tool_call("1", "inspect_media", {"file_path": note})]),
            llm_message(
                "PLAN: save a note; the folder I pick is outside the run folder.",
                [
                    tool_call(
                        "2", "write_artifact", {"filename": "n.md", "content": "# hi", "output_dir": str(elsewhere)}
                    )
                ],
            ),
            llm_message("Done. Saved n.md."),
        ]
    )
    out = tmp_path / "out"
    result = await run_agent("Inspect the folder", [str(folder)], out, max_steps=10, max_cost_inr=1.0, llm_client=llm)

    assert result["status"] == "completed"
    assert (out / "artifacts" / "n.md").read_text(encoding="utf-8") == "# hi"  # confined to the run folder
    assert not elsewhere.exists()
    by_name = {t["function"]["name"]: t["function"]["parameters"] for t in llm.tools_seen}
    assert "source_lang" in by_name["translate_text"]["properties"]  # real schemas reach the LLM
    report = read_json(out / "report.json")
    assert any("Expanded folder" in a for a in report["assumptions"])
    assert all(r["plan"] for r in read_trace(out / "trace.jsonl") if r["tool"] != "llm_final_response")


async def test_e2e_translate_speak_verify_pipeline(tmp_path: Path) -> None:
    _require_ffmpeg()

    def speak(args: dict[str, Any]) -> dict[str, Any]:
        make_wav(Path(args["output_path"]), 4, rate=24000)
        return {
            "ok": True,
            "output_path": args["output_path"],
            "language": "ta",
            "cost_inr": 0.0468,
            "model": "indic-speak",
        }

    def translate(args: dict[str, Any]) -> dict[str, Any]:
        Path(args["output_file"]).write_text(TAMIL, encoding="utf-8")  # the real tool saves its result by reference
        return {
            "ok": True,
            "translation": TAMIL,
            "output_file": args["output_file"],
            "chunks": 1,
            "cost_inr": 0.0002,
            "details": [{"index": 0, "truncated": False, "cache": "miss"}],
            "model": "indic-translate",
        }

    session = FakeSession(
        {
            "translate_text": translate,
            "synthesize_speech": speak,
            "transcribe_audio": lambda a: {
                "ok": True,
                "text": TAMIL,
                "segments": [{"text": TAMIL, "cache": "miss"}],
                "chunks": 1,
                "duration_s": 4.0,
                "cost_inr": 0.0067,
                "model": "indic-transcribe",
            },
        }
    )
    llm = FakeLLM(
        [
            llm_message(
                "PLAN: translate the English greeting.",
                [
                    tool_call(
                        "1",
                        "translate_text",
                        {
                            "text": "Welcome to Chennai! How can I help you today?",
                            "source_lang": "en",
                            "target_lang": "ta",
                            "output_file": "translation_ta.txt",
                        },
                    )
                ],
            ),
            llm_message(
                "PLAN: speak the Tamil text.", [tool_call("2", "synthesize_speech", {"text_file": "translation_ta.txt", "language": "ta"})]
            ),
            llm_message(
                "PLAN: note the voice default.",
                [tool_call("3", "record_assumption", {"assumption": "Greeting was interpreted literally."})],
            ),
            llm_message("Translated and spoken; the audio is AI-generated."),
        ]
    )
    out = tmp_path / "out"
    result = await run_agent(
        "Translate to Tamil and speak it", [], out, max_steps=12, max_cost_inr=2.0, llm_client=llm, session=session
    )

    assert result["status"] == "completed"
    assert session.names() == ["translate_text", "synthesize_speech", "transcribe_audio"]  # back-transcription ran

    report = read_json(out / "report.json")
    checks = {v["check"]: v["status"] for v in report["verification"]}
    assert checks["back-transcription matches input"] == "pass"
    assert checks["complete (not truncated)"] == "pass"
    assert report["verification_summary"]["fail"] == 0
    assert "quality_misses" in report and report["quality_misses"] == []
    assert report["total_cost_inr"] == pytest.approx(0.0002 + 0.0468 + 0.0067)
    assert report["disclosures"][0]["label"] == "AI-generated audio (Bodhan Indic-Speak)"
    assert "Greeting was interpreted literally." in report["assumptions"]

    result_md = (out / "result.md").read_text(encoding="utf-8")
    for section in ("## Assumptions", "## Verification Results", "AI-generated audio (Bodhan Indic-Speak)"):
        assert section in result_md
    assert (out / "artifacts" / "output_speech.wav").is_file()


async def test_cost_precheck_blocks_the_call_before_it_is_made(tmp_path: Path) -> None:
    session = FakeSession({"synthesize_speech": lambda a: {"ok": True}})
    long_text = "word " * 400  # 2000 chars -> about Rs 1.2 at Rs 6 per 10k chars
    llm = FakeLLM(
        [
            llm_message(
                "PLAN: speak everything.", [tool_call("1", "synthesize_speech", {"text": long_text, "language": "hi"})]
            )
        ]
    )
    out = tmp_path / "out"
    result = await run_agent(
        "Read this aloud", [], out, max_steps=10, max_cost_inr=0.05, llm_client=llm, session=session
    )

    assert result["status"] == "halted_budget_exceeded"
    assert session.calls == []  # the paid call was never made
    assert result["cost_inr"] == 0.0
    assert "would exceed" in (out / "result.md").read_text(encoding="utf-8")


async def test_identical_paid_call_is_not_sent_twice(tmp_path: Path) -> None:
    session = FakeSession(
        {
            "translate_text": lambda a: {
                "ok": True,
                "translation": TAMIL,
                "chunks": 1,
                "cost_inr": 0.01,
                "details": [{"index": 0, "truncated": False}],
            }
        }
    )
    same = {"text": "Welcome to Chennai! How can I help you today?", "source_lang": "en", "target_lang": "ta"}
    llm = FakeLLM(
        [
            llm_message("PLAN: translate.", [tool_call("1", "translate_text", same)]),
            llm_message("PLAN: translate again (mistake).", [tool_call("2", "translate_text", same)]),
            llm_message("Done."),
        ]
    )
    out = tmp_path / "out"
    result = await run_agent("Translate", [], out, max_steps=10, max_cost_inr=1.0, llm_client=llm, session=session)
    assert result["status"] == "completed"
    assert session.names() == ["translate_text"]
    assert result["cost_inr"] == pytest.approx(0.01)
    assert read_json(out / "report.json")["dedup_reused"] == 1


async def test_failed_verification_is_reported_not_hidden(tmp_path: Path) -> None:
    session = FakeSession(
        {
            "translate_text": lambda a: {
                "ok": True,
                "translation": TAMIL,
                "chunks": 1,
                "cost_inr": 0.0,
                "details": [{"index": 0, "truncated": True}],
            }
        }
    )
    llm = FakeLLM(
        [
            llm_message(
                "PLAN: translate.",
                [tool_call("1", "translate_text", {"text": "Hello there.", "source_lang": "en", "target_lang": "ta"})],
            ),
            llm_message("Here is the translation."),
        ]
    )
    out = tmp_path / "out"
    result = await run_agent("Translate", [], out, max_steps=10, max_cost_inr=1.0, llm_client=llm, session=session)
    assert result["status"] == "completed_with_issues"
    report = read_json(out / "report.json")
    assert report["verification_summary"]["fail"] == 1
    assert any(m["target"] == "Verification" for m in report["quality_misses"])


async def test_missing_and_empty_inputs_stop_honestly(tmp_path: Path) -> None:
    missing = await run_agent(
        "x", [str(tmp_path / "ghost.wav")], tmp_path / "o1", llm_client=FakeLLM([]), session=FakeSession({})
    )
    assert missing["status"] == "failed_missing_input"
    empty = tmp_path / "empty"
    empty.mkdir()
    res = await run_agent("x", [str(empty)], tmp_path / "o2", llm_client=FakeLLM([]), session=FakeSession({}))
    assert res["status"] == "failed_empty_input"
    for o in ("o1", "o2"):
        assert (tmp_path / o / "result.md").is_file() and (tmp_path / o / "report.json").is_file()