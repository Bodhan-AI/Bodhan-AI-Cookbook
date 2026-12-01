"""Output models shared by several tools. Tool-specific models live with their tool."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LanguageGuess(BaseModel):
    """Language identified from the writing system (and, where scripts are shared, common words)."""

    code: str | None = Field(None, description="ISO code of the most likely language, e.g. 'ta'. Null if no letters.")
    name: str | None = Field(None, description="English name of the language.")
    script: str | None = Field(None, description="Dominant writing system, e.g. 'Tamil', 'Devanagari', 'Latin'.")
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    alternatives: list[str] = Field(default_factory=list, description="Other languages that share this script.")
    method: str = Field("script", description="'script', 'script+words', or 'hint' when the caller's hint was used.")
    note: str | None = None


class Usage(BaseModel):
    """What one tool call consumed from one Bodhan model."""

    model: str = Field(description="Bodhan model id, e.g. 'indic-transcribe'.")
    upstream_requests: int = Field(0, description="Requests actually sent to Bodhan (cache hits excluded).")
    cache_hits: int = Field(0, description="Requests answered from the result cache at no cost.")
    billed_units: float = Field(0.0, description="Billable quantity for the requests sent.")
    unit: Literal["audio_seconds", "output_tokens", "characters", "images"]
    cost_inr: float = Field(0.0, description="Cost of the requests sent, in Indian rupees.")


class Check(BaseModel):
    """One verification check and its outcome."""

    name: str
    passed: bool
    severity: Literal["error", "warning"] = Field("error", description="What a failure of this check means.")
    detail: str = ""


VerificationStatus = Literal["pass", "warn", "fail"]


class Verification(BaseModel):
    status: VerificationStatus = Field(
        description="'pass': every check passed. 'warn': usable, but read the failed warnings. "
        "'fail': a check marked 'error' failed; do not present the output as correct."
    )
    checks: list[Check]
    summary: str


class OutputFile(BaseModel):
    path: str = Field(description="Absolute path of a file this call wrote.")
    role: str = Field(description="What it holds: transcript, segments, translation, audio, markdown, subtitles, ...")
    mime: str
    bytes: int
