"""The CLI exactly as users run it: the agent spawns `python -m bodhan_mcp` over stdio; fakes listen on localhost."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn

from bodhan_agent.__main__ import main
from bodhan_agent.config import AgentConfig
from tests.fakes.fake_bodhan import FakeBodhan, speech_like_wav
from tests.fakes.fake_llm import Conversation, FakeLLM


@contextmanager
def serve(app) -> Iterator[str]:  # type: ignore[no-untyped-def]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)


def recipe(c: Conversation):
    if c.turn == 0:
        clips = c.inputs
        return [
            (
                "submit_plan",
                {
                    "deliverables": [
                        {
                            "id": "d1",
                            "kind": "answer",
                            "language": "en",
                            "description": "Which clips are Telugu, with English text",
                        }
                    ],
                    "steps": ["transcribe each clip", "translate the Telugu ones", "assemble"],
                    "assumptions": [],
                },
            )
        ] + [("transcribe_audio", {"path": p}) for p in clips]  # one turn, run in parallel
    if c.turn == 1:
        telugu = [r for r in c.results("transcribe_audio") if r["language"]["code"] == "te"]
        return [("translate_text", {"target_language": "en", "text_path": r["transcript_path"]}) for r in telugu]
    if c.turn == 2:
        clip_of = {r["transcript_path"]: Path(r["source_path"]).name for r in c.results("transcribe_audio")}
        sections = [
            {"heading": clip_of[r["source_path"]], "path": r["translation_path"]} for r in c.results("translate_text")
        ]
        return [("assemble_document", {"title": "Telugu clips", "output_name": "telugu_clips", "sections": sections})]
    return [
        (
            "finish",
            {
                "status": "success",
                "summary": "Two of the four clips are in Telugu; their English translations are below.",
                "deliverables": [{"path": c.last("assemble_document")["path"], "deliverable_id": "d1"}],
            },
        )
    ]


def test_cli_runs_the_server_over_stdio(tmp_path: Path, monkeypatch):
    inputs = tmp_path / "clips"
    inputs.mkdir()
    clips = [("a.wav", 330), ("b.wav", 220), ("c.wav", 330), ("d.wav", 440)]  # the fake hears 330 Hz as Telugu
    for i, (name, freq) in enumerate(clips):
        speech_like_wav(inputs / name, [(3.0 + 0.4 * i, freq)])  # distinct clips
    fake, llm = FakeBodhan(), FakeLLM(recipe)
    out = tmp_path / "out"
    with serve(fake.app) as bodhan_url, serve(llm.app) as llm_url:
        env = {
            "BODHAN_TRANSCRIBE_KEY": "k1",
            "BODHAN_TRANSLATE_KEY": "k2",
            "BODHAN_SPEAK_KEY": "k3",
            "BODHAN_OCR_KEY": "k4",
            "BODHAN_BASE_URL": bodhan_url,
            "LLM_BASE_URL": f"{llm_url}/v1",
            "LLM_MODEL": "scripted",
            "LLM_API_KEY": "llm-secret-value",
        }
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        code = main(
            [
                "--task",
                "Which of these clips are in Telugu? Give me their English text.",
                "--files",
                str(inputs),
                "--out",
                str(out),
                "--env-file",
                "/nonexistent",
            ]
        )
    report = json.loads((out / "report.json").read_text())
    assert code == 0, report["issues"]
    assert report["status"] == "success" and fake.count("transcribe") == 4 and fake.count("translate") >= 2
    document = (out / report["deliverables"][0]["path"]).read_text()
    assert document.count("## ") == 2 and "a.wav" in document and "c.wav" in document
    for name in ("result.md", "trace.jsonl", "server.log"):
        assert (out / name).exists()
    assert "llm-secret-value" not in (out / "trace.jsonl").read_text()
    assert "llm-secret-value" not in json.dumps(AgentConfig.from_env(env, task="t", files=(), out=out).server_env())
