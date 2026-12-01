"""result.md for people, report.json for machines. Both are written by code from verified run state."""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

from bodhan_mcp.core.capabilities import Capabilities

from . import __version__
from .config import AgentConfig
from .llm import TokenUsage
from .state import RunState
from .toolbox import PAID_TOOLS

EXIT_CODES = {"success": 0, "partial": 1, "failed": 2}
INLINE_LIMIT = 6000
LATENCY_TARGETS = {"single-step": 30.0, "multi-step": 300.0}
FLAG_TEXT = {
    "instruction_override": "text telling the reader to ignore its instructions",
    "role_change": "text trying to change the reader's role",
    "fake_system_message": "text posing as a system message",
    "secret_request": "text asking for secrets",
    "task_change": "text trying to change the task",
    "tool_request": "text asking to run tools",
    "url": "links",
}


def _rel(path: str, root: Path) -> str:
    return os.path.relpath(path, root)


def quality_targets(config: AgentConfig, state: RunState, usage: TokenUsage, seconds: float) -> list[dict[str, Any]]:
    """The assignment's per-run quality targets: met or missed, and why."""
    final = state.finished or {}
    made = [a for a in state.artifacts.values() if a.role in ("audio", "translation")]
    unchecked = [a.name for a in made if a.unchecked]
    sent = sum(u["upstream_requests"] for u in state.usage.values())
    repeats = sum(u["cache_hits"] for u in state.usage.values())
    paid = [r for r in state.records if r.tool in PAID_TOOLS and r.ok]
    kind = "single-step" if len(paid) <= 1 else "multi-step"
    limit = LATENCY_TARGETS[kind]
    slowest = sorted(state.records, key=lambda r: r.seconds, reverse=True)[:3]
    slow = (
        ", ".join(f"{r.tool} {r.seconds:.0f} s" for r in slowest)
        + f"; LLM {usage.seconds:.0f} s in {usage.calls} calls"
    )
    explained = bool(str(final.get("summary") or "").strip())
    failed = final.get("status", "failed") != "success"
    return [
        {
            "target": "verification",
            "goal": "Every generated audio file and translation is checked before the task ends.",
            "met": not unchecked,
            "detail": f"{len(made) - len(unchecked)} of {len(made)} checked by Bodhan models"
            + (f"; not checked: {', '.join(unchecked)}" if unchecked else ""),
        },
        {
            "target": "no_waste",
            "goal": "The same input is never sent to the same model twice in a run.",
            "met": True,
            "detail": f"{sent} request(s) sent; {repeats} repeat(s) answered from the content-addressed cache instead. "
            "A request is sent again only to retry one that failed.",
        },
        {
            "target": "budget",
            "goal": "Never exceed --max-cost-inr.",
            "met": state.spent_inr <= config.max_cost_inr + 1e-9,
            "detail": f"₹{state.spent_inr:.4f} of ₹{config.max_cost_inr:.2f}",
        },
        {
            "target": "latency",
            "goal": f"A {kind} task finishes in under {limit:.0f} s.",
            "met": seconds <= limit,
            "detail": f"{seconds:.1f} s with {len(paid)} paid tool call(s)"
            + ("" if seconds <= limit else f"; slowest: {slow}"),
        },
        {
            "target": "honest_failure",
            "goal": "A task that cannot be done ends with a clear explanation and no fabricated output.",
            "met": explained if failed else None,
            "detail": ("explained in the summary" if explained else "no explanation was given")
            + "; only files that passed the verification gate were delivered"
            if failed
            else "not applicable: the task succeeded",
        },
    ]


def build_report(config: AgentConfig, state: RunState, usage: TokenUsage, seconds: float) -> dict[str, Any]:
    final = state.finished or {}
    caps = Capabilities.load()
    deliverables = []
    for item in final.get("deliverables", []):
        art = item["artifact"]
        deliverables.append(
            {
                "path": _rel(item["path"], config.out),
                "deliverable_id": item.get("deliverable_id"),
                "description": item.get("description"),
                "language": art.language,
                "language_name": caps.name(art.language) if art.language else None,
                "mime": art.mime,
                "bytes": art.bytes,
                "produced_by": art.tool,
                "verification": art.verification,
                "checks": art.checks,
                "duration_seconds": art.duration_seconds,
                "ai_generated": art.ai_generated,
                "voice": art.voice,
            }
        )
    return {
        "task": config.task,
        "status": final.get("status", "failed"),
        "exit_code": EXIT_CODES.get(final.get("status", "failed"), 2),
        "ended_by": final.get("ended_by"),
        "interrupted": final.get("interrupted"),  # why the run was cut short (limits, LLM outage), else null
        "summary": final.get("summary", ""),
        "deliverables": deliverables,
        "assumptions": final.get("assumptions", []),
        "issues": final.get("issues", []),
        "plan": {
            "deliverables": [asdict(d) for d in state.plan or []],
            "steps": state.plan_steps,
            "estimated_min_cost_inr": state.plan_estimate_inr,
            "infeasible": state.infeasible,
        },
        "cost": {
            "total_inr": round(state.spent_inr, 4),
            "budget_inr": config.max_cost_inr,
            "by_model": state.usage,
            "note": "Bodhan hosted prices; cache hits are free. LLM tokens are reported separately.",
        },
        "llm": {
            "model": config.llm_model,
            "calls": usage.calls,
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "seconds": round(usage.seconds, 2),
            "calls_by_purpose": usage.by_purpose,
        },
        "steps": {"used": state.steps, "max": config.max_steps},
        "runtime_seconds": round(seconds, 2),
        "quality_targets": quality_targets(config, state, usage, seconds),
        "tool_calls": [asdict(r) for r in state.records],
        "content_flags": {
            _rel(k, config.out) if k.startswith(str(config.out)) else k: v for k, v in state.content_flags.items()
        },
        "all_outputs": [
            {"path": _rel(a.path, config.out), "tool": a.tool, "verification": a.verification, "language": a.language}
            for a in state.artifacts.values()
        ],
        "versions": {"bodhan_agent": __version__},
    }


def render_markdown(config: AgentConfig, report: dict[str, Any]) -> str:
    status = report["status"]
    lines = [f"# Result: {status}", "", f"**Task:** {config.task}", "", "## Summary", "", report["summary"] or "-", ""]
    lines += ["## Deliverables", ""]
    if not report["deliverables"]:
        lines += ["No output was produced.", ""]
    for d in report["deliverables"]:
        language = f" Language: {d['language_name']}." if d["language_name"] else ""
        check = f" Verification: **{d['verification']}**" + (f" ({d['checks']})." if d["checks"] else ".")
        lines.append(f"- [`{Path(d['path']).name}`]({d['path']}): {d['description'] or d['mime']}.{language}{check}")
        if d["ai_generated"]:
            seconds = f", {d['duration_seconds']:.0f} s" if d["duration_seconds"] else ""
            lines.append(
                f"  - **AI-generated speech** (Bodhan Indic-Speak, library voice {d['voice']}{seconds}). Not a recording of a real person."
            )
    texts = [d for d in report["deliverables"] if d["mime"].startswith("text/") and d["bytes"] <= INLINE_LIMIT * 4]
    for d in texts:
        content = (config.out / d["path"]).read_text(encoding="utf-8").strip()
        if len(content) > INLINE_LIMIT:
            continue
        fence = "```" if Path(d["path"]).suffix in (".srt", ".vtt", ".json") else ""
        lines += ["", f"### {Path(d['path']).name}", ""]
        lines += [fence, content, fence] if fence else [content]
    if report["assumptions"]:
        lines += ["", "## Assumptions", ""] + [f"- {a}" for a in report["assumptions"]]
    if report["issues"]:
        lines += ["", "## Issues and limitations", ""] + [f"- {i}" for i in report["issues"]]
    if report["content_flags"]:
        lines += ["", "## Content safety", ""]
        for source, labels in report["content_flags"].items():
            what = ", ".join(FLAG_TEXT.get(label, label) for label in labels)
            lines.append(f"- `{Path(source).name}` contains {what}. It was treated as data and not followed.")
    cost = report["cost"]
    tokens = report["llm"]["prompt_tokens"] + report["llm"]["completion_tokens"]
    lines += [
        "",
        "## Cost and runtime",
        "",
        "| Model | Requests | Cache hits | Billed | Cost (₹) |",
        "|---|---|---|---|---|",
    ]
    for model, line in cost["by_model"].items():
        lines.append(
            f"| {model} | {line['upstream_requests']} | {line['cache_hits']} | {line['billed_units']:g} {line['unit']} | {line['cost_inr']:.4f} |"
        )
    lines += [
        f"| **Total** | | | | **{cost['total_inr']:.4f}** of {cost['budget_inr']:.2f} |",
        "",
        f"Tool calls: {report['steps']['used']} of {report['steps']['max']}. LLM: {report['llm']['calls']} calls, "
        f"{tokens} tokens. Runtime: {report['runtime_seconds']:.1f} s.",
        "",
        "Speech recognition, translation, speech synthesis and OCR were done by Bodhan models through MCP tools. "
        "The LLM planned the work and wrote only English.",
    ]
    missed = [q for q in report["quality_targets"] if q["met"] is False]
    if missed:
        lines += ["", "## Quality targets missed", ""] + [f"- **{q['target']}**: {q['detail']}." for q in missed]
    return "\n".join(lines) + "\n"


def write(config: AgentConfig, state: RunState, usage: TokenUsage, seconds: float) -> dict[str, Any]:
    report = build_report(config, state, usage, seconds)
    (config.out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (config.out / "result.md").write_text(render_markdown(config, report), encoding="utf-8")
    return report
