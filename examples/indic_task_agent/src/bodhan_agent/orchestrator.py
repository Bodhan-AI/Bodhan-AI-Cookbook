"""The agent loop: plan, call tools, verify, stay within budget, finish honestly."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from bodhan_mcp.core.capabilities import Capabilities

from . import prompts
from .config import AgentConfig
from .firewall import planner_view
from .guards import indic_error, indic_violations
from .llm import LLM, LLMError, ToolCall
from .local_tools import NAMES as LOCAL_TOOLS
from .local_tools import SCHEMAS as LOCAL_SCHEMAS
from .local_tools import LocalTools
from .state import RunState, ToolRecord
from .toolbox import AGENT_CONTROLLED, PAID_TOOLS, PLANNER_TOOLS, Toolbox
from .trace import Trace

NEEDS_PLAN = PAID_TOOLS | {"build_subtitles"}
INPUT_FIELDS = (
    "path", "name", "kind", "format", "duration_seconds", "has_audio", "pages", "char_count", "text_format",
    "language", "content_flags", "suggested_tools", "estimates", "notes", "error",
)  # fmt: skip


def _err(code: str, message: str, hint: str | None = None, retryable: bool = False) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "hint": hint, "retryable": retryable}}


def result_summary(result: dict[str, Any]) -> str:
    """A short line for the trace: outcome, verification and files written, never the content itself."""
    if isinstance(error := result.get("error"), dict):
        return f"{error.get('code')}: {str(error.get('message') or '')[:200]}"
    parts = []
    if isinstance(verification := result.get("verification"), dict):
        parts.append(f"verification {verification.get('status')} ({str(verification.get('summary') or '')[:160]})")
    parts += [f"{key}={result[key]}" for key in ("accepted", "status") if isinstance(result.get(key), str | bool)]
    if isinstance(result.get("infeasible"), list) and result["infeasible"]:
        parts.append("infeasible: " + "; ".join(map(str, result["infeasible"]))[:200])
    written = [o["path"] for o in result.get("outputs") or [] if isinstance(o, dict) and "path" in o]
    written += [result["path"]] if isinstance(result.get("path"), str) else []
    if written:
        parts.append("wrote " + ", ".join(Path(p).name for p in written[:4]) + (" ..." if len(written) > 4 else ""))
    return "; ".join(parts) or "ok"


class Agent:
    def __init__(
        self, config: AgentConfig, llm: LLM, toolbox: Toolbox, trace: Trace, missing: list[str] | None = None
    ) -> None:
        self.config, self.llm, self.toolbox, self.trace = config, llm, toolbox, trace
        self.missing = missing or []
        self.caps = Capabilities.load()
        self.state = RunState(task=config.task, budget_inr=config.max_cost_inr, max_steps=config.max_steps)
        self.local = LocalTools(config, self.state, llm, trace, self.caps)
        self.started = time.monotonic()
        self._budget_lock = asyncio.Lock()

    def _time_left(self) -> float:
        return self.config.max_seconds - (time.monotonic() - self.started)

    # -- preparation: free calls the planner would otherwise spend steps on -------------------

    async def _prepare(self) -> tuple[list[dict[str, Any]], dict[str, str]]:
        is_error, caps = await self.toolbox.call("list_capabilities", {}, 60)
        self.state.capabilities = None if is_error else caps
        if not is_error and not any((caps.get("keys_configured") or {}).values()):
            self.state.issues.append("No Bodhan API key is configured; every model call will fail.")
        summaries: list[dict[str, Any]] = []
        for path in self.config.files:
            is_error, payload = await self.toolbox.call("inspect_media", {"path": str(path), "recursive": True}, 120)
            if is_error:
                summaries.append({"path": str(path), "error": payload.get("error", {}).get("message")})
                continue
            for info in payload.get("files", []):
                self.state.inputs[info["path"]] = info
                self.state.flag(info["path"], info.get("content_flags") or [])
                summaries.append(
                    planner_view({k: info.get(k) for k in INPUT_FIELDS if info.get(k) not in (None, [], "")})
                )
        languages = {}
        if self.state.capabilities:
            for key, label in (
                ("speech_to_text", "speech-to-text (Indic-Transcribe)"),
                ("translation", "translation (Indic-Translate)"),
                ("speech_synthesis", "speech synthesis (Indic-Speak)"),
            ):
                langs = (self.state.capabilities.get(key) or {}).get("languages") or {}
                languages[label] = ", ".join(f"{c} {n}" for c, n in langs.items())
            languages["OCR (Indic-OCR)"] = "Indian scripts and English in images and PDFs"
        self.trace.event("prepared", inputs=list(self.state.inputs), missing=self.missing, issues=self.state.issues)
        return summaries, languages

    # -- the loop ------------------------------------------------------------------------

    async def run(self) -> dict[str, Any]:
        summaries, languages = await self._prepare()
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": prompts.PLANNER.format(
                    budget=f"{self.config.max_cost_inr:.2f}", max_steps=self.config.max_steps
                ),
            },
            {
                "role": "user",
                "content": prompts.planner_user(
                    self.config.task,
                    summaries,
                    self.missing,
                    languages,
                    self.config.max_cost_inr,
                    self.config.max_steps,
                ),
            },
        ]
        schemas = self.toolbox.schemas() + LOCAL_SCHEMAS
        reason, idle = "", 0
        while self.state.finished is None:
            if self.state.steps >= self.config.max_steps:
                reason = f"the step limit ({self.config.max_steps} tool calls) was reached"
                break
            if self._time_left() <= 0:
                reason = f"the time limit ({self.config.max_seconds:.0f} s) was reached"
                break
            try:
                reply = await asyncio.wait_for(
                    self.llm.chat(messages, tools=schemas, purpose="plan"), self._time_left()
                )
            except TimeoutError:
                reason = f"the time limit ({self.config.max_seconds:.0f} s) was reached"
                break
            except LLMError as exc:
                reason = f"the LLM endpoint failed ({exc})"
                break
            self.trace.event("llm_turn", content=reply.content, tool_calls=[asdict(c) for c in reply.tool_calls])
            messages.append(reply.message)
            if not reply.tool_calls:
                idle += 1
                if idle > 2:
                    reason = "the planner stopped calling tools without finishing"
                    break
                messages.append(
                    {
                        "role": "user",
                        "content": "Continue with a tool call. When the task is done or cannot be done, call finish.",
                    }
                )
                continue
            idle = 0
            for call, result in zip(reply.tool_calls, await self._execute_turn(reply.tool_calls), strict=True):
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": json.dumps(result, ensure_ascii=False)}
                )
        if self.state.finished is None:
            self.local.auto_finish(reason)
        self.trace.event(
            "finished",
            status=self.state.finished["status"],
            ended_by=self.state.finished["ended_by"],
            spent_inr=self.state.spent_inr,
        )
        return self.state.finished

    async def _execute_turn(self, calls: list[ToolCall]) -> list[dict[str, Any]]:
        """Run one turn's calls: independent calls in parallel, finish last, never past the step limit."""
        allowed = max(0, self.config.max_steps - self.state.steps)
        results: dict[str, dict[str, Any]] = {}
        runnable = calls[:allowed]
        for call in calls[allowed:]:
            results[call.id] = _err("STEP_LIMIT", "Not run: the step limit was reached.")
        normal = [c for c in runnable if c.name != "finish"]
        finishes = [c for c in runnable if c.name == "finish"]
        paid = sum(1 for c in normal if c.name in PAID_TOOLS)
        share = self.state.remaining_inr / paid if paid else 0.0  # parallel paid calls split what is left
        outcomes = await asyncio.gather(*(self._execute(c, share) for c in normal))
        results.update({c.id: r for c, r in zip(normal, outcomes, strict=True)})
        for i, call in enumerate(finishes):
            if i or self.state.finished:
                results[call.id] = _err("ALREADY_FINISHED", "The run has finished.")
            else:
                results[call.id] = await self._execute(call, 0.0)
        return [results[c.id] for c in calls]

    async def _execute(self, call: ToolCall, budget_share: float) -> dict[str, Any]:
        self.state.steps += 1
        step, started = self.state.steps, time.monotonic()
        try:
            args = json.loads(call.arguments or "{}")
        except ValueError:
            args = None
        if not isinstance(args, dict):
            result = _err("INVALID_ARGUMENTS", "The arguments were not a JSON object.")
            self._record(step, call.name, "", {}, result, started)
            return result
        why = str(args.pop("why", ""))[:300]
        self.trace.event("tool_call", step=step, tool=call.name, why=why, arguments=args)
        if violations := indic_violations(args, self.config.task):
            result = indic_error(violations)
            self.trace.event("guard", step=step, tool=call.name, rule="indic_text", words=len(violations))
        elif call.name in LOCAL_TOOLS:
            try:
                result = await self.local.dispatch(call.name, args, step)
            except LLMError as exc:
                result = _err("LLM_UNAVAILABLE", f"The writer LLM failed: {exc}", retryable=True)
        elif call.name in PLANNER_TOOLS:
            result = await self._mcp(call.name, args, step, budget_share)
        else:
            result = _err(
                "UNKNOWN_TOOL",
                f"There is no tool named {call.name}.",
                "Available: " + ", ".join([*PLANNER_TOOLS, *sorted(LOCAL_TOOLS)]),
            )
        view = planner_view(result)
        self._record(step, call.name, why, args, result, started)
        return view

    async def _mcp(self, name: str, args: dict[str, Any], step: int, budget_share: float) -> dict[str, Any]:
        if name in NEEDS_PLAN and self.state.plan is None:
            if self.state.infeasible:
                return _err(
                    "PLAN_NOT_ACCEPTED",
                    "The plan was not accepted: " + " ".join(self.state.infeasible),
                    "Call finish with status 'failed'.",
                )
            return _err("PLAN_REQUIRED", f"Call submit_plan before {name}.")
        for key in AGENT_CONTROLLED:
            args.pop(key, None)
        if name in PAID_TOOLS:
            cap = round(min(budget_share, self.state.remaining_inr), 4)
            if cap <= 0:
                return _err(
                    "BUDGET_EXHAUSTED",
                    f"The budget of ₹{self.config.max_cost_inr:.2f} is spent.",
                    "Finish with what you have.",
                )
            if self.config.dry_run:
                return _err("DRY_RUN", f"Dry run: {name} was not called (it costs money).", "Finish now.")
            args["max_cost_inr"] = cap
        timeout = max(1.0, min(self.config.call_timeout, self._time_left()))
        self.trace.event("tool_sent", step=step, tool=name, arguments=args)
        is_error, payload = await self.toolbox.call(name, args, timeout)
        async with self._budget_lock:
            if is_error:
                self.state.charge(payload)
            else:
                self.state.ingest(name, step, payload)
        self.trace.event("tool_result", step=step, tool=name, is_error=is_error, payload=payload)
        return payload

    def _record(
        self, step: int, tool: str, why: str, args: dict[str, Any], result: dict[str, Any], started: float
    ) -> None:
        """One trace line per step: the reason, tool, arguments sent, result summary, latency and cost."""
        error = result.get("error") if isinstance(result.get("error"), dict) else None
        record = ToolRecord(
            step=step,
            tool=tool,
            why=why,
            ok=error is None,
            error_code=error.get("code") if error else None,
            cost_inr=float(result.get("cost_inr") or 0.0),
            seconds=round(time.monotonic() - started, 3),
        )
        self.state.records.append(record)
        self.trace.event(
            "step",
            **asdict(record),
            arguments=args,
            result=result_summary(result),
            spent_inr=round(self.state.spent_inr, 6),
        )
