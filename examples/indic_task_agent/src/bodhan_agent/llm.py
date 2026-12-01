"""The agent's LLM: any OpenAI-compatible chat endpoint (LLM_BASE_URL, LLM_MODEL, LLM_API_KEY)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openai
from openai import AsyncOpenAI


class LLMError(Exception):
    """The LLM endpoint failed in a way retries cannot fix."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass
class Reply:
    content: str | None
    tool_calls: list[ToolCall]
    finish_reason: str | None
    message: dict[str, Any]


@dataclass
class TokenUsage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    by_purpose: dict[str, int] = field(default_factory=dict)


_TEXT_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>|```(?:json)?\s*(\{.*?\})\s*```", re.S)
# Optional request fields some endpoints refuse, and what to send instead (None: leave the field out). OpenAI's
# reasoning models, for one, accept only their default temperature and want max_completion_tokens.
OPTIONAL_FIELDS: dict[str, str | None] = {"temperature": None, "max_tokens": "max_completion_tokens"}
# Hidden reasoning counts against max_completion_tokens, so a short answer still needs this much room.
REASONING_TOKEN_FLOOR = 1024
# A longer wait than the endpoint asks for (a spent daily quota, say) is not worth blocking a run: report it instead.
MAX_RETRY_WAIT = 60.0


def _out_of_quota(exc: Exception) -> bool:
    """A 429 that waiting cannot fix: OpenAI also answers 429 when the account has no credit left."""
    return isinstance(exc, openai.RateLimitError) and (
        "insufficient_quota" in (exc.type, exc.code) or exc.code == "credit_balance_exhausted"
    )


def _error(exc: openai.APIStatusError) -> dict[str, Any]:
    """The error object of a failed response. Gemini wraps it in a list, which the SDK leaves unparsed."""
    body = exc.body[0] if isinstance(exc.body, list) and exc.body else exc.body
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        body = body["error"]
    return body if isinstance(body, dict) else {}


def _reason(exc: openai.APIError) -> str:
    """The endpoint's own explanation, first line only (Gemini appends quota details and links)."""
    message = _error(exc).get("message") if isinstance(exc, openai.APIStatusError) else None
    return str(message or exc.message).strip().split("\n")[0][:300]


def _retry_after(exc: openai.APIError) -> float | None:
    """The wait the endpoint asked for, in seconds: a Retry-After header, or Gemini's RetryInfo ("62648s")."""
    if not isinstance(exc, openai.APIStatusError):
        return None
    with contextlib.suppress(KeyError, ValueError):
        return float(exc.response.headers["retry-after"])
    for detail in _error(exc).get("details") or []:
        delay = str(detail.get("retryDelay", "")) if isinstance(detail, dict) else ""
        if match := re.fullmatch(r"(\d+(?:\.\d+)?)s", delay):
            return float(match.group(1))
    return None


def _duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def _calls_from_text(content: str) -> list[ToolCall]:
    """Some servers return tool calls as text (no tool parser). Recover {"name", "arguments"} objects."""
    found = [a or b for a, b in _TEXT_CALL.findall(content)]
    if not found and content.strip().startswith("{"):
        found = [content.strip()]
    calls = []
    for raw in found:
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        items = data.get("tool_calls", [data]) if isinstance(data, dict) else []
        for item in items:
            fn = item.get("function", item) if isinstance(item, dict) else {}
            name, args = fn.get("name"), fn.get("arguments", fn.get("parameters", {}))
            if isinstance(name, str):
                arguments = args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)
                calls.append(ToolCall(f"call_{uuid.uuid4().hex[:12]}", name, arguments))
    return calls


class LLM:
    RETRYABLE = (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError)

    def __init__(
        self,
        model: str,
        base_url: str | None,
        api_key: str,
        log_dir: Path | None = None,
        *,
        timeout: float = 180.0,
        max_attempts: int = 4,
        http_client: Any = None,  # an httpx2.AsyncClient (openai's HTTP library); tests inject a fake
    ) -> None:
        self.model = model
        self.client = AsyncOpenAI(
            base_url=base_url, api_key=api_key, timeout=timeout, max_retries=0, http_client=http_client
        )
        self.log_dir = log_dir
        self.max_attempts = max_attempts
        self.usage = TokenUsage()
        self.refused: dict[str, str | None] = {}  # optional fields this endpoint refused, learnt from the first refusal
        if log_dir:
            log_dir.mkdir(parents=True, exist_ok=True)

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        purpose: str,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> Reply:
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": temperature}
        if tools:
            kwargs |= {"tools": tools, "tool_choice": "auto"}
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        started = time.monotonic()
        response = await self._create(kwargs)
        elapsed = time.monotonic() - started
        if not response.choices:
            raise LLMError("The LLM returned no choices.")
        choice = response.choices[0]
        msg = choice.message
        calls = [ToolCall(c.id, c.function.name, c.function.arguments or "{}") for c in (msg.tool_calls or [])]
        if tools and not calls and msg.content:
            calls = _calls_from_text(msg.content)
        message: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
        if calls:
            message["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}} for c in calls
            ]
            # Gemini 3 refuses the next turn unless each call's thought signature (extra_content) comes back with it.
            for echoed, native in zip(message["tool_calls"], msg.tool_calls or [], strict=False):
                if extra := (native.model_extra or {}).get("extra_content"):
                    echoed["extra_content"] = extra
        self._account(purpose, response, elapsed)
        self._log(purpose, self._accepted(kwargs), message, choice.finish_reason, response, elapsed)
        return Reply(msg.content, calls, choice.finish_reason, message)

    async def _create(self, kwargs: dict[str, Any]) -> Any:
        attempt = 0
        while True:
            request = self._accepted(kwargs)
            try:
                return await self.client.chat.completions.create(**request)
            except self.RETRYABLE as exc:
                if _out_of_quota(exc):
                    raise LLMError(f"The LLM account has no quota left: {_reason(exc)}") from exc
                wait = _retry_after(exc)
                if wait is not None and wait > MAX_RETRY_WAIT:
                    raise LLMError(f"The LLM endpoint asks to retry in {_duration(wait)}: {_reason(exc)}") from exc
                attempt += 1
                if attempt == self.max_attempts:
                    raise LLMError(
                        f"LLM endpoint unavailable after {attempt} attempts ({type(exc).__name__}): {_reason(exc)}"
                    ) from exc
                await asyncio.sleep(max(wait or 0.0, min(30.0, 2.0**attempt) * (0.5 + random.random() / 2)))
            except openai.BadRequestError as exc:
                # Each optional field can be refused once, so this resends at most len(OPTIONAL_FIELDS) times.
                if not (name := self._refused_field(exc, request)):
                    raise LLMError(f"LLM endpoint rejected the request (HTTP 400): {_reason(exc)}") from exc
                self.refused[name] = OPTIONAL_FIELDS[name]
            except openai.APIStatusError as exc:
                raise LLMError(f"LLM endpoint rejected the request (HTTP {exc.status_code}): {_reason(exc)}") from exc

    def _accepted(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        """The request in the form this endpoint accepts: refused optional fields left out or renamed."""
        request = dict(kwargs)
        for name, replacement in self.refused.items():
            if name in request:
                value = request.pop(name)
                if replacement == "max_completion_tokens":
                    request[replacement] = max(value, REASONING_TOKEN_FLOOR)
                elif replacement:
                    request[replacement] = value
        return request

    @staticmethod
    def _refused_field(exc: openai.BadRequestError, request: dict[str, Any]) -> str | None:
        """The optional field a 400 refused, from the error's `param` or, if it names none, its message."""
        if exc.param:
            return exc.param if exc.param in OPTIONAL_FIELDS and exc.param in request else None
        message = _reason(exc).lower()
        return next((f for f in OPTIONAL_FIELDS if f in request and f in message and "support" in message), None)

    def _account(self, purpose: str, response: Any, elapsed: float) -> None:
        u = self.usage
        u.calls += 1
        u.seconds += elapsed
        if response.usage:
            u.prompt_tokens += response.usage.prompt_tokens or 0
            u.completion_tokens += response.usage.completion_tokens or 0
        u.by_purpose[purpose] = u.by_purpose.get(purpose, 0) + 1

    def _log(
        self, purpose: str, request: dict, message: dict, finish: str | None, response: Any, elapsed: float
    ) -> None:
        if not self.log_dir:
            return
        record = {
            "purpose": purpose,
            "model": self.model,
            "seconds": round(elapsed, 3),
            "request": {k: v for k, v in request.items() if k != "tools"}
            | {"tools": [t["function"]["name"] for t in request.get("tools", [])]},
            "response": {
                "message": message,
                "finish_reason": finish,
                "usage": response.usage.model_dump() if response.usage else None,
            },
        }
        path = self.log_dir / f"{self.usage.calls:03d}-{purpose}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    async def aclose(self) -> None:
        await self.client.close()
