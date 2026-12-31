from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _cell(value: Any) -> str:
    """Make a value safe for a Markdown table cell."""
    return str(value).replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


class RunTracer:
    """Writes trace.jsonl while running and result.md + report.json at the end."""

    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir
        self.artifacts_dir = out_dir / "artifacts"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)

        self.trace_path = self.out_dir / "trace.jsonl"
        self.report_path = self.out_dir / "report.json"
        self.result_path = self.out_dir / "result.md"
        self.trace_path.write_text("", encoding="utf-8")

        self.models_used: set[str] = set()
        self.files_written: list[str] = []
        self.assumptions: list[str] = []
        self.verification: list[dict[str, Any]] = []
        self.disclosures: list[dict[str, str]] = []
        self.steps: list[dict[str, Any]] = []  # compact in-memory copy used for "Steps Completed"

    # ------------------------------------------------------------------ recording

    def log_step(
        self,
        step: int,
        tool_name: str,
        inputs: dict[str, Any],
        output_summary: str,
        latency_ms: float,
        cost_inr: float = 0.0,
        cached: bool = False,
        model_used: str | None = None,
        plan: str | None = None,
        ok: bool | None = None,
    ) -> None:
        if model_used:
            self.models_used.add(model_used)
        record = {
            "step": step,
            "timestamp": datetime.now(UTC).isoformat(),
            "plan": (plan or "").strip()[:800],
            "tool": tool_name,
            "inputs": inputs,
            "ok": ok,
            "output_summary": str(output_summary)[:600],
            "latency_ms": round(latency_ms, 2),
            "cost_inr": round(cost_inr, 6),
            "cached": cached,
        }
        self.steps.append({"step": step, "tool": tool_name, "ok": ok, "cost_inr": round(cost_inr, 6), "cached": cached})
        with self.trace_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def add_assumption(self, text: str) -> None:
        text = (text or "").strip()
        if text and text not in self.assumptions:
            self.assumptions.append(text)

    def add_verification(self, step: int, tool: str, check: str, status: str, detail: str) -> None:
        self.verification.append(
            {"step": step, "tool": tool, "check": check, "status": status, "detail": str(detail)[:400]}
        )

    def add_disclosure(self, file_path: str, label: str) -> None:
        rel = self._rel(file_path)
        if not any(d["file"] == rel for d in self.disclosures):
            self.disclosures.append({"file": rel, "label": label})

    # ------------------------------------------------------------------ output

    def _rel(self, file_path: str | Path) -> str:
        p = Path(file_path)
        try:
            return p.resolve().relative_to(self.out_dir.resolve()).as_posix()
        except (ValueError, OSError):
            return p.as_posix()

    def verification_summary(self) -> dict[str, int]:
        summary = {"pass": 0, "warn": 0, "fail": 0}
        for v in self.verification:
            summary[v["status"]] = summary.get(v["status"], 0) + 1
        return summary

    def finalize(
        self,
        task: str,
        final_answer: str,
        status: str,
        total_steps: int,
        total_cost_inr: float,
        total_latency_ms: float,
        *,
        quality_misses: list[dict[str, str]] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        quality_misses = quality_misses or []
        self.files_written = [
            p.relative_to(self.out_dir).as_posix() for p in sorted(self.artifacts_dir.rglob("*")) if p.is_file()
        ]
        vsum = self.verification_summary()

        md: list[str] = [
            "# Bodhan Agent Execution Result",
            "",
            f"- **Status:** `{status}`",
            f"- **Task:** {task}",
            f"- **Steps:** {total_steps} | **Total Cost:** ₹{total_cost_inr:.4f} | **Latency:** {total_latency_ms:.0f} ms",
        ]
        if vsum["fail"]:
            md.append(
                f"- **WARNING:** {vsum['fail']} verification check(s) FAILED. Do not treat the output as fully correct."
            )
        md += ["", "## Output", "", (final_answer or "").strip() or "(no final message)", ""]

        md += ["## Assumptions", ""]
        md += [f"- {a}" for a in self.assumptions] or ["- None recorded."]
        md.append("")

        md += ["## Verification Results", ""]
        if self.verification:
            md += ["| Step | Tool | Check | Status | Detail |", "|---|---|---|---|---|"]
            for v in self.verification:
                md.append(
                    f"| {v['step']} | {_cell(v['tool'])} | {_cell(v['check'])} | {v['status'].upper()} | {_cell(v['detail'])} |"
                )
            md.append("")
            md.append(f"Summary: {vsum['pass']} pass, {vsum['warn']} warn, {vsum['fail']} fail.")
        else:
            md.append("No generated outputs needed verification in this run.")
        md.append("")

        if self.disclosures:
            md += ["## Disclosures", ""]
            md += [f"- `{d['file']}`: {d['label']}" for d in self.disclosures]
            md.append("")

        if quality_misses:
            md += ["## Quality Target Misses", ""]
            md += [f"- **{m['target']}:** {m['reason']}" for m in quality_misses]
            md.append("")

        if self.steps:
            md += ["## Steps Completed", ""]
            for s in self.steps:
                state = "ok" if s["ok"] else ("error" if s["ok"] is False else "n/a")
                reuse = ", cache" if s["cached"] else ""
                md.append(f"{s['step']}. `{s['tool']}`: {state}{reuse}, ₹{s['cost_inr']:.4f}")
            md.append("")

        if self.files_written:
            md += ["## Generated Artifacts", ""]
            md += [f"- [{Path(f).name}]({f})" for f in self.files_written]
            md.append("")

        self.result_path.write_text("\n".join(md), encoding="utf-8")

        report: dict[str, Any] = {
            "status": status,
            "task": task,
            "total_steps": total_steps,
            "total_cost_inr": round(total_cost_inr, 6),
            "total_latency_ms": round(total_latency_ms, 2),
            "models_used": sorted(self.models_used),
            "files_written": self.files_written,
            "assumptions": self.assumptions,
            "verification": self.verification,
            "verification_summary": vsum,
            "disclosures": self.disclosures,
            "quality_misses": quality_misses,
        }
        if extra:
            report.update(extra)
        self.report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str), encoding="utf-8")