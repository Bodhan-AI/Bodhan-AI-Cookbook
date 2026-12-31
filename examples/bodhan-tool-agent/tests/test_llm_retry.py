"""The agent retries transient LLM errors (rate limit, 5xx) but not daily-quota errors."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from bodhan_agent.agent import _retry_after_seconds, _Run
from bodhan_agent.budget import BudgetTracker
from bodhan_agent.tracer import RunTracer


class _HttpError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def _make_run(tmp_path: Path, outcomes: list) -> tuple[_Run, list]:
    calls: list = []

    async def create(**kwargs):
        calls.append(kwargs)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    llm = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    run = _Run(None, llm, "test-model", RunTracer(tmp_path / "out"), BudgetTracker(timeout_sec=600), 30.0)
    return run, calls


@pytest.fixture(autouse=True)
def _no_real_sleep(monkeypatch):
    async def fake_sleep(_seconds):
        return None

    monkeypatch.setattr("bodhan_agent.agent.asyncio.sleep", fake_sleep)


def test_retry_after_parsing() -> None:
    assert _retry_after_seconds("Please try again in 1m19.488s.", 5) == pytest.approx(79.488)
    assert _retry_after_seconds("Please try again in 7.5s", 5) == pytest.approx(7.5)
    assert _retry_after_seconds("Please try again in 250ms", 5) == 5
    assert _retry_after_seconds("no hint here", 5) == 5


async def test_rate_limit_is_retried_then_succeeds(tmp_path: Path) -> None:
    run, calls = _make_run(tmp_path, [_HttpError(429, "Rate limit. Please try again in 2s"), "OK"])
    assert await run._chat([], []) == "OK"
    assert len(calls) == 2


async def test_server_error_is_retried(tmp_path: Path) -> None:
    run, calls = _make_run(tmp_path, [_HttpError(503, "overloaded"), "OK"])
    assert await run._chat([], []) == "OK"
    assert len(calls) == 2


async def test_daily_quota_is_not_retried(tmp_path: Path) -> None:
    err = _HttpError(429, "Rate limit reached on tokens per day (TPD). Please try again in 1m19s")
    run, calls = _make_run(tmp_path, [err, "OK"])
    with pytest.raises(_HttpError):
        await run._chat([], [])
    assert len(calls) == 1


async def test_gives_up_after_max_attempts(tmp_path: Path) -> None:
    errs = [_HttpError(429, "slow down. Please try again in 1s")] * 3
    run, calls = _make_run(tmp_path, [*errs, "OK"])
    with pytest.raises(_HttpError):
        await run._chat([], [])
    assert len(calls) == 3