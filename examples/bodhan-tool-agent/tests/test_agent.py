import asyncio
from pathlib import Path

import pytest

from bodhan_agent.agent import run_agent
from bodhan_agent.budget import BudgetExceededError, BudgetTracker


def test_budget_tracker_halts_on_max_steps() -> None:
    tracker = BudgetTracker(max_steps=1, max_cost_inr=2.0, timeout_sec=60.0)
    tracker.check_before_step()
    tracker.record_step(0.01)
    with pytest.raises(BudgetExceededError):
        tracker.check_before_step()

def test_budget_tracker_halts_on_max_cost() -> None:
    tracker = BudgetTracker(max_steps=10, max_cost_inr=0.05, timeout_sec=60.0)
    with pytest.raises(BudgetExceededError):
        tracker.record_step(0.06)

def test_agent_missing_file_returns_honest_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "dummy-key")
    res = asyncio.run(
        run_agent(
            task="Transcribe missing file",
            files=["non_existent_audio_12345.wav"],
            out_dir=tmp_path / "out",
        )
    )
    assert res["status"] == "failed_missing_input"
    assert (tmp_path / "out" / "result.md").exists()
    assert (tmp_path / "out" / "report.json").exists()