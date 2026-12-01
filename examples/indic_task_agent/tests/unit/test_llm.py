"""The LLM client copes with endpoint quirks seen live: refused fields, thought signatures, quotas, rate limits."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bodhan_agent import llm as llm_module
from bodhan_agent.llm import LLM, LLMError
from tests.fakes.fake_llm import FakeLLM

pytestmark = pytest.mark.anyio
MESSAGES = [{"role": "system", "content": "You write short English text."}, {"role": "user", "content": "Write."}]
REASONING_MODEL = {
    "temperature": {
        "code": "unsupported_value",
        "message": "Unsupported value: 'temperature' does not support 0.0 with this model. "
        "Only the default (1) value is supported.",
    },
    "max_tokens": {
        "code": "unsupported_parameter",
        "message": "Unsupported parameter: 'max_tokens' is not supported with this model. "
        "Use 'max_completion_tokens' instead.",
    },
}


@pytest.mark.parametrize("names_the_field", [True, False], ids=["param", "message-only"])
async def test_refused_fields_are_left_out_or_renamed_and_remembered(tmp_path: Path, names_the_field: bool) -> None:
    rejects = {k: v if names_the_field else v | {"param": None} for k, v in REASONING_MODEL.items()}
    fake = FakeLLM(recipe=lambda conversation: "done", rejects=rejects)
    llm = LLM("reasoning-model", "http://fake-llm/v1", "test", tmp_path, http_client=fake.http_client())
    for _ in range(2):
        assert (await llm.chat(MESSAGES, purpose="write", max_tokens=50)).content
    sent = [("temperature" in r, "max_tokens" in r, r.get("max_completion_tokens")) for r in fake.requests]
    # The first call learns both refusals; the second sends the accepted form straight away. The cap is raised to
    # the floor because a reasoning model's hidden reasoning counts against max_completion_tokens.
    floor = 1024
    assert sent == [(True, True, None), (False, True, None), (False, False, floor), (False, False, floor)]
    assert llm.usage.calls == 2
    logged = json.loads((tmp_path / "001-write.json").read_text())["request"]
    assert "temperature" not in logged and logged["max_completion_tokens"] == floor  # the log shows what was sent


async def test_an_empty_balance_fails_at_once_with_a_clear_message(tmp_path: Path) -> None:
    error = {"status": 429, "type": "insufficient_quota", "code": "credit_balance_exhausted"}
    fake = FakeLLM(recipe=lambda conversation: "done", rejects={"messages": error | {"message": "No credits left."}})
    llm = LLM("any-model", "http://fake-llm/v1", "test", tmp_path, http_client=fake.http_client())
    with pytest.raises(LLMError, match=r"no quota left.*No credits left"):
        await llm.chat(MESSAGES, purpose="write")
    assert len(fake.requests) == 1  # unlike a rate limit, waiting cannot fix this, so it is not retried


async def test_a_spent_daily_quota_fails_at_once_with_the_endpoints_reason(tmp_path: Path) -> None:
    """Gemini's free tier answers a spent daily quota with a RetryInfo hours away, in a list the SDK leaves as is."""
    error = {
        "status": 429,
        "listed": True,
        "code": 429,
        "message": "You exceeded your current quota, please check your plan and billing details.\n"
        "* Quota exceeded for metric: generate_content_free_tier_requests, limit: 20",
        "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "62648s"}],
    }
    fake = FakeLLM(recipe=lambda conversation: "done", rejects={"messages": error})
    llm = LLM("gemini-like", "http://fake-llm/v1", "test", tmp_path, http_client=fake.http_client())
    with pytest.raises(LLMError, match=r"retry in 17 h 24 min: You exceeded your current quota, please check"):
        await llm.chat(MESSAGES, purpose="write")
    assert len(fake.requests) == 1  # no retry within the run could help


async def test_a_short_wait_the_endpoint_asks_for_is_honoured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(llm_module, "asyncio", SimpleNamespace(sleep=sleep))  # record the waits, without waiting
    error = {"status": 429, "headers": {"retry-after": "45"}, "message": "Rate limit reached for requests."}
    fake = FakeLLM(recipe=lambda conversation: "done", rejects={"messages": error})
    llm = LLM("any-model", "http://fake-llm/v1", "test", tmp_path, max_attempts=3, http_client=fake.http_client())
    with pytest.raises(LLMError, match=r"after 3 attempts \(RateLimitError\): Rate limit reached"):
        await llm.chat(MESSAGES, purpose="write")
    assert len(fake.requests) == 3 and waits == [45.0, 45.0]  # the endpoint's wait, not the shorter backoff


async def test_tool_calls_go_back_with_their_thought_signatures(tmp_path: Path) -> None:
    """Gemini 3 refuses the next turn unless each tool call comes back with its signature (in extra_content)."""
    fake = FakeLLM(recipe=lambda c: [("add", {"a": 2, "b": 3})] if c.turn == 0 else "5", signatures=True)
    llm = LLM("gemini-like", "http://fake-llm/v1", "test", tmp_path, http_client=fake.http_client())
    params = {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}}
    tools = [{"type": "function", "function": {"name": "add", "description": "Add.", "parameters": params}}]
    messages = list(MESSAGES)
    first = await llm.chat(messages, purpose="plan", tools=tools)
    messages += [first.message, {"role": "tool", "tool_call_id": first.tool_calls[0].id, "content": "5"}]
    assert (await llm.chat(messages, purpose="plan", tools=tools)).content == "5"
    echoed = fake.requests[1]["messages"][2]["tool_calls"][0]
    assert echoed["extra_content"] == {"google": {"thought_signature": "sig-call_1"}}
    assert set(echoed) == {"id", "type", "function", "extra_content"}  # nothing else is echoed


async def test_other_rejections_fail_at_once(tmp_path: Path) -> None:
    error = {"code": "context_length_exceeded", "message": "This model's maximum context length is 8192 tokens."}
    fake = FakeLLM(recipe=lambda conversation: "done", rejects={"messages": error})
    llm = LLM("small-model", "http://fake-llm/v1", "test", tmp_path, http_client=fake.http_client())
    with pytest.raises(LLMError, match="maximum context length"):
        await llm.chat(MESSAGES, purpose="write")
    assert len(fake.requests) == 1
