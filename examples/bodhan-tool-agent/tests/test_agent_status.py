"""Honest status, the Indian-language-text guard, and file-aware cost/verification.

The LLM is scripted and Bodhan tools are faked, so no keys or network are needed.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from test_e2e import TAMIL, FakeLLM, FakeSession, llm_message, read_json, read_trace, tool_call

from bodhan_agent.agent import _arg_text, _signature, estimate_cost_inr, run_agent
from bodhan_mcp.client import price_speak

AUTH_ERROR = {"ok": False, "error": {"code": "auth_failed", "message": "key rejected", "retryable": False}}


def _write_artifact(args: dict[str, Any]) -> dict[str, Any]:
    dest = Path(args["output_dir"]) / args["filename"]
    dest.write_text(args.get("content", ""), encoding="utf-8")
    return {"ok": True, "path": str(dest), "bytes": dest.stat().st_size, "cost_inr": 0.0}


async def _run(tmp_path: Path, session: FakeSession, script: list[Any], task: str = "Do the task") -> tuple[dict, Path]:
    out = tmp_path / "out"
    result = await run_agent(task, [], out, max_steps=15, max_cost_inr=2.0, llm_client=FakeLLM(script), session=session)
    return result, out


async def test_tool_failure_with_no_output_is_not_reported_as_completed(tmp_path: Path) -> None:
    session = FakeSession({"transcribe_audio": lambda a: AUTH_ERROR})
    script = [
        llm_message("PLAN: transcribe.", [tool_call("1", "transcribe_audio", {"file_path": "x.wav"})]),
        llm_message("I am unable to produce the transcript because the service rejected the key."),
    ]
    result, out = await _run(tmp_path, session, script)
    assert result["status"] == "failed_tool_error"  # no keyword like "cannot complete" is needed
    assert result["message"]  # the CLI prints why
    report = read_json(out / "report.json")
    assert report["unresolved_tool_failures"] == {"transcribe_audio": "auth_failed"}
    assert any(m["target"] == "Tool failures" for m in report["quality_misses"])


async def test_partial_output_is_completed_with_issues(tmp_path: Path) -> None:
    session = FakeSession({"write_artifact": _write_artifact, "transcribe_audio": lambda a: AUTH_ERROR})
    script = [
        llm_message("PLAN: save a note.", [tool_call("1", "write_artifact", {"filename": "a.txt", "content": "hi"})]),
        llm_message("PLAN: transcribe.", [tool_call("2", "transcribe_audio", {"file_path": "x.wav"})]),
        llm_message("One file was saved; the transcription failed."),
    ]
    result, out = await _run(tmp_path, session, script)
    assert result["status"] == "completed_with_issues"
    assert (out / "artifacts" / "a.txt").is_file()


async def test_a_recovered_failure_is_still_completed(tmp_path: Path) -> None:
    replies = [AUTH_ERROR, {"ok": True, "text": "hello world again", "segments": [], "chunks": 1, "cost_inr": 0.0}]
    session = FakeSession({"transcribe_audio": lambda a: replies.pop(0)})
    script = [
        llm_message("PLAN: try.", [tool_call("1", "transcribe_audio", {"file_path": "x.wav"})]),
        llm_message("PLAN: retry.", [tool_call("2", "transcribe_audio", {"file_path": "x.wav", "language": "en"})]),
        llm_message("Transcribed."),
    ]
    result, _ = await _run(tmp_path, session, script)
    assert result["status"] == "completed"


async def test_unsupported_language_is_cannot_complete_without_magic_words(tmp_path: Path) -> None:
    err = {"ok": False, "error": {"code": "unsupported_language", "message": "no fr", "retryable": False}}
    session = FakeSession({"translate_text": lambda a: err})
    script = [
        llm_message(
            "PLAN: translate.",
            [tool_call("1", "translate_text", {"text": "Hello", "source_lang": "en", "target_lang": "fr"})],
        ),
        llm_message("French is not offered by these tools, so there is nothing to deliver."),
    ]
    result, _ = await _run(tmp_path, session, script)
    assert result["status"] == "cannot_complete"


async def test_llm_written_indian_text_is_blocked_before_the_tool_runs(tmp_path: Path) -> None:
    session = FakeSession({"write_artifact": _write_artifact})
    script = [
        llm_message(
            "PLAN: save it.", [tool_call("1", "write_artifact", {"filename": "ta.txt", "content": TAMIL})]
        ),
        llm_message("I will save the translation from its file instead."),
    ]
    result, out = await _run(tmp_path, session, script)
    assert session.calls == []  # the tool never saw the Tamil text
    trace = read_trace(out / "trace.jsonl")
    assert trace[0]["ok"] is False and "indic_text_in_arguments" in trace[0]["output_summary"]
    assert TAMIL not in (out / "trace.jsonl").read_text(encoding="utf-8")
    assert read_json(out / "report.json")["blocked_indic_arguments"] == 1
    assert result["status"] == "completed"


async def test_text_the_user_wrote_in_the_task_may_be_passed_on(tmp_path: Path) -> None:
    translate = {"ok": True, "translation": "Welcome", "chunks": 1, "cost_inr": 0.0, "details": []}
    session = FakeSession({"translate_text": lambda a: translate})
    script = [
        llm_message(
            "PLAN: translate the user's sentence.",
            [tool_call("1", "translate_text", {"text": TAMIL, "source_lang": "ta", "target_lang": "en"})],
        ),
        llm_message("Done."),
    ]
    result, _ = await _run(tmp_path, session, script, task=f"Translate this into English: {TAMIL}")
    assert [name for name, _ in session.calls] == ["translate_text"]
    assert result["status"] == "completed"


def test_cost_and_dedup_see_the_content_of_text_file(tmp_path: Path) -> None:
    f = tmp_path / "t.txt"
    f.write_text("a" * 500, encoding="utf-8")
    args = {"text_file": str(f), "language": "hi"}
    assert _arg_text(args) == "a" * 500
    assert estimate_cost_inr("synthesize_speech", args) == pytest.approx(price_speak(500))
    first = _signature("synthesize_speech", args)
    f.write_text("b" * 500, encoding="utf-8")
    assert _signature("synthesize_speech", args) != first  # new content must not reuse the old audio
    assert json.loads(first.split(":", 1)[1])["text"] == "a" * 500