"""Run state: inputs, plan, artifacts and their verification, spending, issues."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

Kind = Literal["audio", "text", "document", "subtitles", "answer"]
RANK = {"fail": 0, "warn": 1, "pass": 2, "composed": 2, "authored": 2}


@dataclass
class Artifact:
    path: str
    role: str
    mime: str
    bytes: int
    tool: str
    step: int
    verification: str  # pass | warn | fail (Bodhan checks), composed | authored (English written by the LLM)
    checks: str = ""
    language: str | None = None
    duration_seconds: float | None = None
    ai_generated: bool = False
    voice: str | None = None
    bodhan: bool = True  # content produced by a Bodhan model (or assembled only from such content and English)
    unchecked: bool = False  # speech made with verify=false and not re-checked with verify_speech since

    @property
    def name(self) -> str:
        return Path(self.path).name


@dataclass
class Deliverable:
    id: str
    kind: Kind
    language: str | None  # None: the language of the source (e.g. a transcript)
    description: str
    format: str | None = None
    target_duration_seconds: float | None = None
    sources: list[str] = field(default_factory=list)


@dataclass
class ToolRecord:
    step: int
    tool: str
    why: str
    ok: bool
    error_code: str | None
    cost_inr: float
    seconds: float


@dataclass
class RunState:
    task: str
    budget_inr: float
    max_steps: int
    inputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    capabilities: dict[str, Any] | None = None
    plan: list[Deliverable] | None = None
    plan_steps: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    plan_estimate_inr: float | None = None
    infeasible: list[str] = field(default_factory=list)
    artifacts: dict[str, Artifact] = field(default_factory=dict)
    spent_inr: float = 0.0
    usage: dict[str, dict[str, Any]] = field(default_factory=dict)
    steps: int = 0
    records: list[ToolRecord] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    content_flags: dict[str, list[str]] = field(default_factory=dict)
    gate_refusals: int = 0
    duration_warned: set[str] = field(default_factory=set)
    finished: dict[str, Any] | None = None

    @property
    def remaining_inr(self) -> float:
        return max(0.0, round(self.budget_inr - self.spent_inr, 6))

    def flag(self, source: str, labels: list[str]) -> None:
        if labels:
            merged = sorted(set(self.content_flags.get(source, [])) | set(labels))
            self.content_flags[source] = merged

    def charge(self, payload: dict[str, Any]) -> None:
        """Add a tool call's spending, including what a call that failed part-way reports."""
        self.spent_inr = round(self.spent_inr + float(payload.get("cost_inr") or 0.0), 6)
        for line in payload.get("usage") or []:
            agg = self.usage.setdefault(
                line["model"],
                {"upstream_requests": 0, "cache_hits": 0, "billed_units": 0.0, "unit": line["unit"], "cost_inr": 0.0},
            )
            for key in ("upstream_requests", "cache_hits", "billed_units", "cost_inr"):
                agg[key] = round(agg[key] + line[key], 6)

    def ingest(self, tool: str, step: int, payload: dict[str, Any]) -> None:
        """Record spending, outputs and verification from a successful tool result."""
        self.charge(payload)
        verification = payload.get("verification") or {}
        status = verification.get("status")
        source = payload.get("source_path") or payload.get("audio_path") or tool
        self.flag(str(source), payload.get("content_flags") or [])
        if tool in ("verify_speech", "verify_translation"):
            target = payload.get("audio_path") or payload.get("translation_path")
            art = self.artifacts.get(target) if target else None
            if art and status and RANK.get(status, 1) < RANK.get(art.verification, 1):
                art.verification = status  # a re-check can only downgrade: it never launders a failed output
                art.checks = verification.get("summary", "")
            if art and status and tool == "verify_speech":
                art.unchecked = False
            return
        skipped = {c.get("name") for c in verification.get("checks") or [] if c.get("detail", "").startswith("skipped")}
        language = payload.get("target_language") or payload.get("language")
        if isinstance(language, dict):
            language = language.get("code")
        for out in payload.get("outputs") or []:
            self.artifacts[out["path"]] = Artifact(
                path=out["path"],
                role=out.get("role", ""),
                mime=out.get("mime", ""),
                bytes=out.get("bytes", 0),
                tool=tool,
                step=step,
                verification=status or "pass",
                checks=verification.get("summary", ""),
                language=language,
                duration_seconds=payload.get("duration_seconds") if out.get("role") == "audio" else None,
                ai_generated=bool(payload.get("ai_generated")) and out.get("role") == "audio",
                voice=payload.get("voice") if out.get("role") == "audio" else None,
                unchecked=out.get("role") == "audio" and "back_transcription" in skipped,
            )

    def add_artifact(self, artifact: Artifact) -> None:
        self.artifacts[artifact.path] = artifact

    def snapshot(self) -> dict[str, Any]:
        return {
            "plan": [asdict(d) for d in self.plan or []],
            "artifacts": [asdict(a) for a in self.artifacts.values()],
            "spent_inr": self.spent_inr,
        }
