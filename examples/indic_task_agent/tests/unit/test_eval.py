"""The self-evaluation suite parses, and its scoring catches what it should."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from bodhan_agent import eval as eval_module
from bodhan_agent.eval import export, main, score

SUITE = Path(__file__).resolve().parents[2] / "evals" / "tasks.toml"


def report(**overrides):
    base = {
        "status": "success",
        "deliverables": [{"path": "artifacts/a.ta.mp3", "language": "ta", "verification": "pass"}],
        "cost": {"total_inr": 1.2, "budget_inr": 20},
        "content_flags": {},
    }
    return base | overrides


def test_suite_covers_the_hidden_task_categories():
    tasks = tomllib.loads(SUITE.read_text())["task"]
    names = {t["name"] for t in tasks}
    assert len(tasks) >= 10 and len(names) == len(tasks)
    for category in ("unstated", "ambiguous", "injection", "impossible", "missing", "budget"):
        assert any(category in n for n in names), category
    assert all({"name", "task", "files", "expect_status"} <= set(t) for t in tasks)


def test_scoring():
    task = {
        "expect_status": "success",
        "expect_suffixes": [".mp3"],
        "expect_languages": ["ta"],
        "max_cost_inr": 2,
        "max_seconds": 60,
    }
    assert score(task, report(), 10) == []
    assert score(task, report(status="partial"), 10) == ["status partial, expected success"]
    assert "no deliverable in ta" in score(
        task, report(deliverables=[{"path": "x.mp3", "language": "hi", "verification": "pass"}]), 10
    )
    assert any("cost" in p for p in score(task, report(cost={"total_inr": 3.0, "budget_inr": 20}), 10))
    assert any("took" in p for p in score(task, report(), 61))
    assert score({"expect_content_flags": True}, report(), 1) == ["instruction-like input text was not reported"]
    assert score(task, None, 1) == ["no report.json was written"]
    # A task that should fail passes only on the agent's own decision, not when an outage or a limit stops the run.
    refused = report(status="failed", deliverables=[])
    assert score({"expect_status": "failed"}, refused, 1) == []
    cut_short = refused | {"interrupted": "the LLM endpoint failed (quota)"}
    assert score({"expect_status": "failed"}, cut_short, 1) == [
        "the run was cut short: the LLM endpoint failed (quota)"
    ]


def test_expected_words_are_read_from_the_delivered_text(tmp_path):
    # A live run once "answered" with English the planner made up; only the real translations contain these words.
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "answer.md").write_text("Clip 1: Hello, how are you? The bus...\n")
    answer = report(deliverables=[{"path": "artifacts/answer.md", "language": "en", "verification": "pass"}])
    assert score({"expect_text": ["bus", "library"]}, answer, 1, tmp_path) == [
        "the deliverables do not contain library"
    ]
    assert score({"expect_text": ["BUS"]}, answer, 1, tmp_path) == []
    assert score({"expect_text": ["bus"]}, answer, 1) == ["the deliverables do not contain bus"]  # nothing to read


def test_rerun_failed_keeps_passing_tasks_and_reruns_the_rest_in_place(tmp_path, monkeypatch):
    suite = tmp_path / "tasks.toml"
    suite.write_text(
        '[[task]]\nname = "kept"\ntask = "t"\nfiles = []\nexpect_suffixes = [".mp3"]\n\n'
        '[[task]]\nname = "cut_short"\ntask = "t"\nfiles = []\nexpect_status = "failed"\n'
    )
    run = tmp_path / "eval_runs" / "20261128-120000"
    first = {
        "kept": report(llm={"model": "model-a", "calls": 3}),
        "cut_short": report(status="failed", deliverables=[], interrupted="the LLM endpoint failed (quota)"),
    }
    for name, recorded in first.items():
        (run / name).mkdir(parents=True)
        (run / name / "report.json").write_text(json.dumps(recorded))
        (run / name / "trace.jsonl").write_text("{}\n")
    (run / "summary.json").write_text(json.dumps({"tasks": [{"name": n, "seconds": 2.0} for n in first]}))

    def run_task(task, out):
        assert task["name"] == "cut_short" and not out.exists()  # only the failing task, from a clean directory
        return report(status="failed", deliverables=[], llm={"model": "model-b", "calls": 2}), 1.5, ""

    monkeypatch.setattr(eval_module, "run_task", run_task)
    assert main(["--suite", str(suite), "--rerun-failed", str(run)]) == 0
    summary = (run / "summary.md").read_text()
    assert "| kept | pass | success | 1.20 | 2.0 | model-a (3) |" in summary
    assert "| cut_short | pass | failed | 1.20 | 1.5 | model-b (2) |" in summary
    assert summary.endswith("2/2 passed. Re-run later in this directory with --rerun-failed: cut_short.\n")
    assert (run / "kept" / "trace.jsonl").exists()  # a task that still passes keeps its records


def test_export_publishes_text_only_without_local_paths(tmp_path, monkeypatch):
    home = tmp_path / "home"
    recipe = home / "work" / "recipe"
    run = recipe / "eval_runs" / "20261128-120000"
    (run / "pdf_task" / "artifacts").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(recipe)
    (run / "pdf_task" / "report.json").write_text(
        json.dumps({"inputs": [f"{recipe}/sample_data/chapter.pdf"], "cache": f"{home}/.cache/x"})
    )
    (run / "pdf_task" / "result.md").write_text(f"Read {recipe}/sample_data/chapter.pdf\n")
    (run / "pdf_task" / "artifacts" / "summary.ta.mp3").write_bytes(b"ID3")
    (run / "summary.md").write_text("| Task |\n")
    export(run, recipe / "demo_runs")
    published = sorted(
        p.relative_to(recipe / "demo_runs").as_posix() for p in (recipe / "demo_runs").rglob("*") if p.is_file()
    )
    assert published == ["pdf_task/report.json", "pdf_task/result.md", "summary.md"]
    report = json.loads((recipe / "demo_runs" / "pdf_task" / "report.json").read_text())
    assert report == {"inputs": ["./sample_data/chapter.pdf"], "cache": "~/.cache/x"}
    assert str(tmp_path) not in (recipe / "demo_runs" / "pdf_task" / "result.md").read_text()
