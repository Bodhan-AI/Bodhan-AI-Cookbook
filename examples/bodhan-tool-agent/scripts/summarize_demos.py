"""Build the demo results table for the README from the evidence in demo_runs/ (no hand-copied numbers).

    python scripts/summarize_demos.py                      # print the table
    python scripts/summarize_demos.py --update README.md   # replace the block between the DEMO_TABLE markers
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

START, END = "<!-- DEMO_TABLE_START -->", "<!-- DEMO_TABLE_END -->"
HEADER = (
    "| Folder | Task | Status | Steps | Latency | Cost this run (INR) | Verification | Evidence |\n"
    "|---|---|---|---|---|---|---|---|"
)


def _cached_steps(trace: Path) -> int:
    if not trace.is_file():
        return 0
    count = 0
    for line in trace.read_text(encoding="utf-8").splitlines():
        if line.strip():
            count += bool(json.loads(line).get("cached"))
    return count


def row(run_dir: Path) -> str:
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    summary = {"pass": 0, "warn": 0, "fail": 0}
    for v in report.get("verification", []):
        summary[v["status"]] = summary.get(v["status"], 0) + 1
    cost = float(report.get("total_cost_inr", 0.0))
    cost_text = f"{cost:.4f}" + (" (cache used)" if _cached_steps(run_dir / "trace.jsonl") else "")
    task = " ".join(str(report.get("task", "")).split()).replace("|", "/")
    if len(task) > 90:
        task = task[:87] + "..."
    name = run_dir.name
    evidence = ", ".join(f"[{label}](demo_runs/{name}/{file})" for label, file in
                         (("result", "result.md"), ("trace", "trace.jsonl"), ("report", "report.json")))
    return (
        f"| `{name}` | {task} | `{report.get('status')}` | {report.get('total_steps')} | "
        f"{float(report.get('total_latency_ms', 0.0)) / 1000:.0f} s | {cost_text} | "
        f"{summary['pass']} pass, {summary['warn']} warn, {summary['fail']} fail | {evidence} |"
    )


def build_table(demo_dir: Path) -> str:
    runs = sorted(p for p in demo_dir.iterdir() if (p / "report.json").is_file())
    if not runs:
        raise SystemExit(f"No report.json found under {demo_dir}")
    return "\n".join([HEADER, *(row(p) for p in runs)])


def update_readme(readme: Path, table: str) -> None:
    text = readme.read_text(encoding="utf-8")
    block = f"{START}\n{table}\n{END}"
    new, n = re.subn(re.escape(START) + r".*?" + re.escape(END), lambda _: block, text, flags=re.S)
    if n != 1:
        raise SystemExit(f"{readme} must contain exactly one {START} ... {END} block")
    readme.write_text(new, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo-dir", default="demo_runs", type=Path)
    parser.add_argument("--update", metavar="README", type=Path, help="write the table into this README")
    args = parser.parse_args()
    table = build_table(args.demo_dir)
    if args.update:
        update_readme(args.update, table)
        print(f"Updated {args.update}")
    else:
        print(table)


if __name__ == "__main__":
    main()
