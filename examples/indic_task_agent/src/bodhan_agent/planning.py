"""submit_plan: the planner declares its deliverables; code checks feasibility and cost before anything is spent."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from bodhan_mcp.core import pricing
from bodhan_mcp.core.capabilities import Capabilities

from .state import Deliverable, RunState

KINDS = ("audio", "text", "document", "subtitles", "answer")
SPEECH_CHARS_PER_SECOND = 14.0  # typical rate of Indian-language and English TTS
CHARS_PER_PAGE = 1500
CHARS_PER_IMAGE = 800
WORDS_PER_MINUTE = 140  # English words per minute of speech, for compose_text target_words

DESCRIPTION = (
    "Declare what you will deliver before calling any paid tool. Code checks that every deliverable's language is "
    "supported for its kind (audio needs Indic-Speak; text in an Indian language needs Indic-Translate or the "
    "source model) and that the inputs fit the budget, using a lower-bound cost estimate. If it reports "
    "accepted=false, the task cannot be done as asked: call finish with status 'failed' and explain; do not "
    "substitute a different language or format. You may call it again to revise the plan."
)

PARAMETERS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "deliverables": {
            "type": "array",
            "description": "Every output the task asks for.",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "Short id such as 'd1'."},
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "language": {
                        "type": "string",
                        "description": "Language code or English name; 'source' for the input's own language.",
                    },
                    "format": {"type": "string", "description": "e.g. mp3, wav, md, txt, srt, vtt."},
                    "description": {"type": "string"},
                    "target_duration_seconds": {"type": "number", "description": "For audio of a requested length."},
                    "sources": {"type": "array", "items": {"type": "string"}, "description": "Input file paths used."},
                },
                "required": ["id", "kind", "language", "description"],
            },
        },
        "steps": {"type": "array", "items": {"type": "string"}, "description": "The tool calls you intend, briefly."},
        "assumptions": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Interpretations of anything the task leaves unstated (languages, lengths, voice...).",
        },
    },
    "required": ["deliverables", "steps", "assumptions"],
}


def _source_profile(state: RunState, sources: list[str]) -> tuple[float, float, list[str]]:
    """(cost to read the sources, characters of text they hold, lines of explanation)."""
    infos = [state.inputs[s] for s in sources if s in state.inputs] or list(state.inputs.values())
    cost, chars, lines = 0.0, 0.0, []
    for info in infos:
        kind = info.get("kind")
        if kind in ("audio", "video") and info.get("duration_seconds"):
            seconds = float(info["duration_seconds"])
            cost += pricing.transcribe_cost(seconds)
            chars += seconds * SPEECH_CHARS_PER_SECOND
            lines.append(f"transcribe {info['name']} ({seconds:.0f} s)")
        elif kind == "pdf":
            pages = int(info.get("pages") or 1)
            cost += pricing.ocr_cost(pages)
            chars += pages * CHARS_PER_PAGE
            lines.append(f"OCR {info['name']} ({pages} pages)")
        elif kind == "image":
            frames = int(info.get("pages") or 1)
            cost += pricing.ocr_cost(frames)
            chars += frames * CHARS_PER_IMAGE
            lines.append(f"OCR {info['name']}")
        elif kind == "text":
            chars += float(info.get("char_count") or 0)
    return cost, chars, lines


def estimate(state: RunState, deliverables: list[Deliverable]) -> tuple[float, list[str]]:
    """A lower bound: what the deliverables cannot cost less than, at the hosted prices."""
    sources = sorted({s for d in deliverables for s in d.sources})
    total, chars, lines = _source_profile(state, sources)
    for d in deliverables:
        if d.kind == "audio":
            spoken = d.target_duration_seconds * SPEECH_CHARS_PER_SECOND if d.target_duration_seconds else chars
            total += pricing.speak_cost(int(spoken)) + pricing.transcribe_cost(spoken / SPEECH_CHARS_PER_SECOND)
            lines.append(f"speak and verify ~{spoken:.0f} characters ({d.id})")
        elif d.language not in (None, "en"):
            total += pricing.translate_cost(chars * 0.6)
    return round(total, 4), lines


def submit_plan(state: RunState, caps: Capabilities, args: dict[str, Any]) -> dict[str, Any]:
    raw = args.get("deliverables") or []
    if not isinstance(raw, list) or not raw:
        return {"error": {"code": "INVALID_PLAN", "message": "List at least one deliverable.", "retryable": False}}
    deliverables, infeasible, problems = [], [], []
    for i, item in enumerate(raw):
        item = item if isinstance(item, dict) else {}
        kind = item.get("kind")
        if kind not in KINDS:
            problems.append(f"deliverable {i + 1}: kind must be one of {', '.join(KINDS)}")
            continue
        value = str(item.get("language") or "source").strip()
        code: str | None = None
        if value.lower() not in ("source", "same", "auto", "original", "input"):
            ref = caps.normalize(value)
            code = ref.code if ref else None
            model, capability = ("Indic-Speak", "speak") if kind == "audio" else ("Indic-Translate", "translate")
            ok = (
                ref is None
                or caps.supports(capability, ref.code)
                or (kind != "audio" and caps.supports("transcribe", ref.code))
            )
            if not ok:
                assert ref is not None
                supported = caps.describe(caps.languages(capability))
                what = "speech" if kind == "audio" else "text"
                recognised = ref.in_registry or ref.code in caps.world
                label = f"{ref.name} ({ref.code})" if recognised else f"'{value}' (not a recognised language)"
                infeasible.append(f"{label} {what} is not supported: {model} supports {supported}.")
        duration = item.get("target_duration_seconds")
        deliverables.append(
            Deliverable(
                id=str(item.get("id") or f"d{i + 1}"),
                kind=kind,
                language=code,
                description=str(item.get("description") or ""),
                format=item.get("format"),
                target_duration_seconds=float(duration) if isinstance(duration, int | float) and duration > 0 else None,
                sources=[str(s) for s in item.get("sources") or []],
            )
        )
    if problems:
        return {"error": {"code": "INVALID_PLAN", "message": "; ".join(problems), "retryable": False}}
    cost, lines = estimate(state, deliverables)
    if cost > state.remaining_inr + 1e-9:
        infeasible.append(
            f"The task needs at least ₹{cost:.2f} ({'; '.join(lines)}), above the remaining budget of "
            f"₹{state.remaining_inr:.2f}. Nothing was spent."
        )
    state.assumptions = [str(a) for a in args.get("assumptions") or []]
    state.plan_steps = [str(s) for s in args.get("steps") or []]
    state.plan_estimate_inr = cost
    if infeasible:
        state.plan, state.infeasible = None, infeasible
        return {
            "accepted": False,
            "infeasible": infeasible,
            "next": "Call finish with status 'failed'. Explain why in the summary and say what is possible instead.",
        }
    state.plan, state.infeasible = deliverables, []
    targets = {
        d.id: round(d.target_duration_seconds / 60 * WORDS_PER_MINUTE)
        for d in deliverables
        if d.target_duration_seconds
    }
    return {
        "accepted": True,
        "deliverables": [asdict(d) for d in deliverables],
        "estimated_min_cost_inr": cost,
        "budget_remaining_inr": state.remaining_inr,
        **({"english_words_for_target_durations": targets} if targets else {}),
    }
