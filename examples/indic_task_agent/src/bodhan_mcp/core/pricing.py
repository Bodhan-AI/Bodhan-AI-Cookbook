"""Hosted-price arithmetic in rupees, and the per-call meter that enforces `max_cost_inr`.

Costs are computed from the published price list; Bodhan's own billing is the
source of truth. Cache hits cost nothing and are never metered.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from ..errors import ErrorCode, ToolFailure
from ..models import Usage
from ..settings import MODEL_IDS
from .capabilities import Capabilities

UNITS = {"transcribe": "audio_seconds", "translate": "output_tokens", "speak": "characters", "ocr": "images"}
_ACTIVE: ContextVar[list[Meter] | None] = ContextVar("bodhan_active_meters", default=None)


def _price(name: str) -> float:
    return float(Capabilities.load().pricing()[name])


def transcribe_cost(seconds: float) -> float:
    return seconds / 60 * _price("transcribe_per_audio_minute")


def translate_cost(output_tokens: float) -> float:
    return output_tokens / 10_000 * _price("translate_per_10k_output_tokens")


def speak_cost(characters: int) -> float:
    return characters / 10_000 * _price("speak_per_10k_input_chars")


def ocr_cost(images: int) -> float:
    return images * _price("ocr_per_image")


def estimate_output_tokens(text: str, target: str) -> int:
    """Deliberately generous: Indian scripts often tokenise near one token per character."""
    per_char = 0.45 if target == "en" else 1.2
    return math.ceil(len(text) * per_char) + 16


def estimate_translate_cost(text: str, target: str) -> float:
    return translate_cost(estimate_output_tokens(text, target))


@dataclass
class _Line:
    requests: int = 0
    hits: int = 0
    units: float = 0.0
    cost: float = 0.0


@dataclass
class Meter:
    """Tracks what one tool call spends, and refuses requests that would exceed its cap."""

    cap_inr: float | None = None
    spent: float = 0.0
    reserved: float = 0.0
    lines: dict[str, _Line] = field(default_factory=lambda: defaultdict(_Line))

    def __post_init__(self) -> None:
        active = _ACTIVE.get()
        if active is not None:
            active.append(self)

    def check_estimate(self, estimate: float, what: str) -> None:
        """Fail fast, before any request, when the whole job cannot fit in the cap."""
        if self.cap_inr is not None and estimate > self.cap_inr + 1e-9:
            raise ToolFailure(
                ErrorCode.BUDGET_EXCEEDED,
                f"{what} is estimated at ₹{estimate:.2f}, above max_cost_inr ₹{self.cap_inr:.2f}. Nothing was spent.",
                hint="Raise max_cost_inr, or reduce the input (fewer pages, a shorter text or clip).",
                details={"estimated_cost_inr": round(estimate, 4), "max_cost_inr": self.cap_inr},
            )

    def reserve(self, estimate: float) -> float:
        if self.cap_inr is not None and self.spent + self.reserved + estimate > self.cap_inr + 1e-9:
            raise ToolFailure(
                ErrorCode.BUDGET_EXCEEDED,
                f"The next request (≈ ₹{estimate:.4f}) would take this call past max_cost_inr ₹{self.cap_inr:.2f}; "
                f"₹{self.spent:.4f} was already spent.",
                hint="Raise max_cost_inr or reduce the input. Results obtained so far are cached and will be reused.",
                details={"spent_inr": round(self.spent, 4), "max_cost_inr": self.cap_inr},
            )
        self.reserved += estimate
        return estimate

    def settle(self, capability: str, reserved: float, units: float, cost: float) -> None:
        self.reserved = max(0.0, self.reserved - reserved)
        self.spent += cost
        line = self.lines[capability]
        line.requests += 1
        line.units += units
        line.cost += cost

    def release(self, reserved: float) -> None:
        self.reserved = max(0.0, self.reserved - reserved)

    def hit(self, capability: str) -> None:
        self.lines[capability].hits += 1

    def usage(self) -> list[Usage]:
        return [
            Usage(
                model=MODEL_IDS[cap],
                upstream_requests=line.requests,
                cache_hits=line.hits,
                billed_units=round(line.units, 3),
                unit=UNITS[cap],  # type: ignore[arg-type]
                cost_inr=round(line.cost, 6),
            )
            for cap, line in self.lines.items()
        ]

    @property
    def total(self) -> float:
        return round(self.spent, 6)


@contextmanager
def collect_meters() -> Iterator[list[Meter]]:
    """Collect every Meter created in this context, so a failed call can still report what it spent."""
    meters: list[Meter] = []
    token = _ACTIVE.set(meters)
    try:
        yield meters
    finally:
        _ACTIVE.reset(token)
