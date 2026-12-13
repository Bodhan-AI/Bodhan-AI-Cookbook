from __future__ import annotations

import time
from dataclasses import dataclass


class BudgetExceededError(RuntimeError):
    """Raised when step count, INR spend, or wall-clock timeout is exceeded."""


@dataclass
class BudgetTracker:
    max_steps: int = 20
    max_cost_inr: float = 2.0
    timeout_sec: float = 300.0

    def __post_init__(self) -> None:
        self.start_time = time.monotonic()
        self.steps_used = 0
        self.cost_inr = 0.0

    @property
    def elapsed_sec(self) -> float:
        return round(time.monotonic() - self.start_time, 3)

    def check_before_step(self) -> None:
        if self.steps_used >= self.max_steps:
            raise BudgetExceededError(f"Max steps reached ({self.max_steps}).")
        if self.cost_inr >= self.max_cost_inr:
            raise BudgetExceededError(f"Max cost budget reached (₹{self.max_cost_inr:.2f}).")
        if self.elapsed_sec >= self.timeout_sec:
            raise BudgetExceededError(f"Timeout reached ({self.timeout_sec}s).")

    def record_step(self, step_cost_inr: float = 0.0) -> None:
        self.steps_used += 1
        self.cost_inr = round(self.cost_inr + max(0.0, step_cost_inr), 6)
        if self.cost_inr > self.max_cost_inr:
            raise BudgetExceededError(
                f"Cost budget exceeded: ₹{self.cost_inr:.4f} > ₹{self.max_cost_inr:.2f}"
            )
