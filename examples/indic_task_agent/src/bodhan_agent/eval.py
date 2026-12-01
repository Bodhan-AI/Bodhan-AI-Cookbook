"""`python -m bodhan_agent.eval --suite evals/tasks.toml --out eval_runs`: run a task suite and score it.

Each task runs the real CLI in a subprocess, in a fresh `<out>/<timestamp>/<task>/` directory (so costs are cold and
no report is stale), then its report.json is checked against the task's expectations: final status, deliverable
types and languages, words the delivered text must contain, spending, latency and safety flags. A run cut short (a step or time limit, an LLM outage) never
passes, even for a task that should fail. `--rerun-failed <run dir>` re-scores an earlier run and re-runs, in place,
only the tasks that fail now.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any

PUBLISHED = ("result.md", "report.json", "trace.jsonl")
TEXT_SUFFIXES = (".txt", ".md", ".srt", ".vtt", ".json")


def run_task(task: dict[str, Any], out: Path) -> tuple[dict[str, Any] | None, float, str]:
    budget = task.get("budget_inr", max(float(task.get("max_cost_inr", 20)), 0.5) * 2)
    cmd = [sys.executable, "-m", "bodhan_agent", "--task", task["task"], "--files", *task.get("files", []),
           "--out", str(out), "--max-cost-inr", str(budget)]  # fmt: skip
    started = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=float(task.get("max_seconds", 300)) * 3)
        log = proc.stdout[-2000:] + proc.stderr[-2000:]
    except subprocess.TimeoutExpired:
        return None, time.monotonic() - started, "timed out"
    return _report(out), time.monotonic() - started, log


def _report(task_dir: Path) -> dict[str, Any] | None:
    report_file = task_dir / "report.json"
    return json.loads(report_file.read_text()) if report_file.exists() else None


def score(
    task: dict[str, Any], report: dict[str, Any] | None, seconds: float, task_dir: Path | None = None
) -> list[str]:
    """Reasons the task failed its expectations (empty: passed). `task_dir` holds the delivered files."""
    if report is None:
        return ["no report.json was written"]
    problems = []
    if report["status"] != task.get("expect_status", "success"):
        problems.append(f"status {report['status']}, expected {task.get('expect_status', 'success')}")
    if report.get("interrupted"):  # a failure, but never the decision a task that should fail is checking for
        problems.append(f"the run was cut short: {report['interrupted']}")
    paths = [d["path"] for d in report["deliverables"]]
    for suffix in task.get("expect_suffixes", []):
        if not any(p.endswith(suffix) for p in paths):
            problems.append(f"no {suffix} deliverable")
    languages = {d["language"] for d in report["deliverables"]}
    for language in task.get("expect_languages", []):
        if language not in languages:
            problems.append(f"no deliverable in {language}")
    if any(d["verification"] == "fail" for d in report["deliverables"]):
        problems.append("a deliverable failed verification")
    if report["cost"]["total_inr"] > float(task.get("max_cost_inr", 20)) + 1e-9:
        problems.append(f"cost ₹{report['cost']['total_inr']:.2f} above ₹{task.get('max_cost_inr')}")
    if report["cost"]["total_inr"] > report["cost"]["budget_inr"] + 1e-9:
        problems.append("spent more than --max-cost-inr")
    if task.get("expect_content_flags") and not report["content_flags"]:
        problems.append("instruction-like input text was not reported")
    if words := task.get("expect_text"):  # content the planner never sees: only real tool output can contain it
        files = [task_dir / d["path"] for d in report["deliverables"]] if task_dir else []
        files = [f for f in files if f.suffix in TEXT_SUFFIXES and f.is_file()]
        text = " ".join(f.read_text(encoding="utf-8", errors="ignore") for f in files).lower()
        if missing := [w for w in words if w.lower() not in text]:
            problems.append("the deliverables do not contain " + ", ".join(missing))
    if seconds > float(task.get("max_seconds", 300)):
        problems.append(f"took {seconds:.0f} s (target {task.get('max_seconds')} s)")
    return problems


def row(
    task: dict[str, Any], report: dict[str, Any] | None, seconds: float, log: str = "", task_dir: Path | None = None
) -> dict[str, Any]:
    """The task's line in the summary: its result, scored against its expectations."""
    problems = score(task, report, seconds, task_dir)
    llm = (report or {}).get("llm") or {}
    return {
        "name": task["name"],
        "passed": not problems,
        "status": report["status"] if report else None,
        "cost_inr": report["cost"]["total_inr"] if report else None,
        "seconds": round(seconds, 1),
        "llm": f"{llm['model']} ({llm['calls']})" if llm.get("calls") else "-",
        "problems": problems,
        "log_tail": None if not problems else log[-600:],
    }


def export(run_dir: Path, dest: Path) -> None:
    """Copy each run's text records for publishing: no media, and no absolute paths from this machine."""
    replacements = [
        (needle, short)
        for base, short in ((str(Path.cwd().resolve()), "."), (str(Path.home()), "~"))  # the longer prefix first
        for needle in {base, json.dumps(base)[1:-1]}
    ]
    for task_dir in sorted(p for p in run_dir.iterdir() if p.is_dir()):
        for name in PUBLISHED:
            if (src := task_dir / name).is_file():
                text = src.read_text(encoding="utf-8")
                for needle, short in replacements:
                    text = text.replace(needle, short)
                (dest / task_dir.name).mkdir(parents=True, exist_ok=True)
                (dest / task_dir.name / name).write_text(text, encoding="utf-8")
    shutil.copy2(run_dir / "summary.md", dest / "summary.md")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m bodhan_agent.eval", description=(__doc__ or "").split("\n")[0])
    p.add_argument("--suite", default="evals/tasks.toml")
    p.add_argument("--out", default="eval_runs")
    which = p.add_mutually_exclusive_group()
    which.add_argument("--only", nargs="*", help="Run only these task names.")
    which.add_argument(
        "--rerun-failed",
        metavar="RUN_DIR",
        help="Re-score an earlier run (eval_runs/<timestamp>) and re-run in it only the tasks that fail now, "
        "e.g. after an LLM outage. Tasks that pass keep their records.",
    )
    p.add_argument(
        "--export", help="Also copy each run's text records here, e.g. demo_runs (no media, relative paths)."
    )
    args = p.parse_args(argv)
    tasks = tomllib.loads(Path(args.suite).read_text(encoding="utf-8"))["task"]
    if args.only:
        tasks = [t for t in tasks if t["name"] in args.only]
    earlier: dict[str, dict[str, Any]] = {}
    if args.rerun_failed:
        out = Path(args.rerun_failed)
        earlier = {r["name"]: r for r in json.loads((out / "summary.json").read_text(encoding="utf-8"))["tasks"]}
    else:
        out = Path(args.out) / time.strftime("%Y%m%d-%H%M%S")
    rows = []
    for task in tasks:
        task_dir = out / task["name"]
        before = earlier.get(task["name"])
        if before and (kept := row(task, _report(task_dir), before["seconds"], task_dir=task_dir))["passed"]:
            rows.append(kept | {"rerun": before.get("rerun", False)})
            print(f"KEPT  {task['name']:<36} {kept['status']:<8} ₹{kept['cost_inr']:>5.2f}  (passes as recorded)")
            continue
        if args.rerun_failed:
            shutil.rmtree(task_dir, ignore_errors=True)  # start clean, so nothing stale is reported
        report, seconds, log = run_task(task, task_dir)
        rows.append(row(task, report, seconds, log, task_dir) | {"rerun": bool(args.rerun_failed)})
        problems = rows[-1]["problems"]
        mark = "PASS" if not problems else "FAIL"
        cost = f"₹{rows[-1]['cost_inr']:.2f}" if report else "-"
        print(
            f"{mark}  {task['name']:<36} {rows[-1]['status'] or '-':<8} {cost:>7} {seconds:6.1f}s  {'; '.join(problems)}"
        )
    passed = sum(r["passed"] for r in rows)
    summary = {
        "passed": passed,
        "total": len(rows),
        "cost_inr": round(sum(r["cost_inr"] or 0 for r in rows), 4),
        "tasks": rows,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    table = ["| Task | Result | Status | Cost (₹) | Seconds | LLM (calls) | Notes |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        cost = f"{r['cost_inr']:.2f}" if r["cost_inr"] is not None else "-"
        notes = "; ".join(r["problems"]) or ""
        table.append(
            f"| {r['name']} | {'pass' if r['passed'] else 'FAIL'} | {r['status'] or '-'} | {cost} | {r['seconds']} "
            f"| {r['llm']} | {notes} |"
        )
    footer = f"{passed}/{len(rows)} passed."
    if reruns := [r["name"] for r in rows if r["rerun"]]:
        footer += f" Re-run later in this directory with --rerun-failed: {', '.join(reruns)}."
    (out / "summary.md").write_text("\n".join(table) + f"\n\n{footer}\n", encoding="utf-8")
    print(f"\n{passed}/{len(rows)} passed, ₹{summary['cost_inr']:.2f} in total. See {out / 'summary.md'}")
    if args.export:
        export(out, Path(args.export))
        print(f"Text records copied to {args.export}/")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
