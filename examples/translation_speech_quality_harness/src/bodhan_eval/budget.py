from decimal import Decimal


class BudgetExceeded(ValueError):
    pass


_limit: Decimal | None = None
_reserved = Decimal("0")
_skipped_calls = 0
_unpriced_calls = 0


def configure_budget(max_cost_inr: float | None) -> None:
    global _limit, _reserved, _skipped_calls, _unpriced_calls
    _limit = Decimal(str(max_cost_inr)) if max_cost_inr is not None else None
    _reserved = Decimal("0")
    _skipped_calls = 0
    _unpriced_calls = 0


def require_live_call(
    service: str,
    estimate: Decimal | None = None,
    *,
    allow_unpriced: bool = False,
) -> None:
    global _reserved, _skipped_calls, _unpriced_calls

    if estimate is None and allow_unpriced and _limit != 0:
        _unpriced_calls += 1
        return

    if _limit == 0:
        reason = "cache miss and --max-cost-inr is 0"
    elif _limit is not None and estimate is None:
        reason = "cost is unknown under an active budget cap"
    elif _limit is not None and estimate is not None and _reserved + estimate > _limit:
        reason = f"estimated cost ₹{estimate} exceeds remaining budget ₹{_limit - _reserved}"
    else:
        if estimate is not None:
            _reserved += estimate
        return

    _skipped_calls += 1
    raise BudgetExceeded(f"{service} skipped: {reason}.")


def budget_summary() -> dict:
    return {
        "limit_inr": float(_limit) if _limit is not None else None,
        "estimated_reserved_inr": float(_reserved),
        "calls_skipped": _skipped_calls,
        "unpriced_judge_calls": _unpriced_calls,
    }