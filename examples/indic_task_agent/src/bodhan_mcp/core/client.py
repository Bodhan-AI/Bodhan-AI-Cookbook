"""Async client for the four Bodhan models.

Every request passes through, in order: the result cache (single-flight), the
call's cost meter, a per-model adaptive concurrency limit, and retries with
jittered exponential backoff that honours Retry-After. A 429's Retry-After holds
back every request for that model, since the gateway refuses them all until then.
HTTP failures become structured `ToolFailure`s; callers get typed results and
never see HTTP.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import random
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from .. import __version__
from ..errors import ErrorCode, ToolFailure
from ..settings import CAPABILITIES, KEY_ENV, MODEL_IDS, Settings
from . import pricing
from .cache import ResultCache
from .pricing import Meter

log = logging.getLogger(__name__)


class AdaptiveLimiter:
    """Concurrency limit that halves on HTTP 429 and creeps back up after successes (AIMD)."""

    def __init__(self, limit: int) -> None:
        self.max = max(1, limit)
        self.limit = self.max
        self.resume_at = 0.0  # event-loop time before which no request starts (a 429's Retry-After)
        self._active = 0
        self._successes = 0
        self._cond = asyncio.Condition()

    @contextlib.asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        async with self._cond:
            await self._cond.wait_for(lambda: self._active < self.limit)
            self._active += 1
        try:
            while (pause := self.resume_at - asyncio.get_running_loop().time()) > 0:
                await asyncio.sleep(pause)
            yield
        finally:
            async with self._cond:
                self._active -= 1
                self._cond.notify_all()

    def pause(self, seconds: float) -> None:
        self.resume_at = max(self.resume_at, asyncio.get_running_loop().time() + seconds)

    def penalize(self) -> None:
        self.limit = max(1, self.limit // 2)
        self._successes = 0

    def reward(self) -> None:
        self._successes += 1
        if self.limit < self.max and self._successes >= self.limit:
            self.limit += 1
            self._successes = 0

    def cap(self, server_limit: int) -> None:
        if server_limit >= 1:
            self.max = min(self.max, server_limit)
            self.limit = min(self.limit, self.max)


@dataclass(frozen=True)
class Transcription:
    text: str
    cached: bool
    request_id: str | None


@dataclass(frozen=True)
class Translation:
    text: str
    truncated: bool
    output_tokens: int
    tokens_estimated: bool
    cached: bool
    request_id: str | None


@dataclass(frozen=True)
class Speech:
    audio: bytes
    cached: bool
    request_id: str | None


@dataclass(frozen=True)
class OcrPage:
    markdown: str
    blocks: list[dict[str, Any]]
    cached: bool
    request_id: str | None


MAX_RETRY_AFTER = 60.0  # a longer Retry-After is not worth blocking a tool call for; it is reported instead
# The gateway's parallel-request limit: a generic header name, and the per-key one LiteLLM sends (Bodhan's gateway).
PARALLEL_LIMIT_HEADERS = ("x-ratelimit-limit-parallel-requests", "x-ratelimit-api_key-limit-max_parallel_requests")


def _backoff(attempt: int, retry_after: float | None) -> float | None:
    base = min(16.0, 0.8 * 2 ** (attempt - 1))
    delay = base / 2 + random.uniform(0, base / 2)
    if retry_after is not None:
        if retry_after > MAX_RETRY_AFTER:
            return None
        delay = max(delay, retry_after)
    return delay


def _detail_message(detail: Any) -> str:
    """A FastAPI-style error `detail`, minus the `input` it echoes: the caller's text must never leak into errors."""
    if isinstance(detail, str):
        return detail
    items = detail if isinstance(detail, list) else [detail]
    parts = []
    for item in items:
        if isinstance(item, dict):
            loc = ".".join(str(p) for p in item.get("loc") or [] if p != "body")
            msg = item.get("msg") or item.get("message") or item.get("type") or ""
            parts.append(f"{loc}: {msg}" if loc and msg else str(msg or loc))
    return "; ".join(p for p in parts if p) or "the request was rejected"


def _chat_content(body: dict[str, Any]) -> tuple[str, str | None]:
    choice = (body.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not isinstance(content, str):
        raise ValueError("no message content")
    return content, choice.get("finish_reason")


def _first_int(mapping: dict[str, Any], *names: str) -> int | None:
    for name in names:
        value = mapping.get(name)
        if isinstance(value, int | float) and value >= 0:
            return int(value)
    return None


class BodhanClient:
    def __init__(
        self, settings: Settings, cache: ResultCache, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        self.cache = cache
        self._http = httpx.AsyncClient(
            base_url=settings.base_url,
            timeout=httpx.Timeout(settings.http_timeout, connect=15.0),
            transport=transport,
            headers={"User-Agent": f"bodhan-mcp/{__version__}"},
        )
        self._limiters = {cap: AdaptiveLimiter(settings.max_concurrency) for cap in CAPABILITIES}
        self._translate_via_chat = settings.translate_route == "chat"
        self._route_known = settings.translate_route != "auto"
        self._route_probe = asyncio.Lock()  # in auto mode, one request finds the route while the others wait
        self.requests = dict.fromkeys(CAPABILITIES, 0)
        self.retries = dict.fromkeys(CAPABILITIES, 0)

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- public model calls ----------------------------------------------------

    async def transcribe(
        self, wav: bytes, seconds: float, language: str | None, meter: Meter | None = None
    ) -> Transcription:
        key = self._key("transcribe", {"language": language}, wav)

        async def compute() -> tuple[bytes, float, float]:
            data = {"model": MODEL_IDS["transcribe"]}
            if language:
                data["language"] = language
            resp = await self._send(
                "transcribe", "/v1/audio/transcriptions", data=data, files={"file": ("audio.wav", wav, "audio/wav")}
            )
            body = self._json(resp, "transcribe")
            text = body.get("text")
            if not isinstance(text, str):
                raise self._bad_response("transcribe", "the response has no `text` field")
            blob = {"text": text, "request_id": self._request_id(resp, body)}
            return json.dumps(blob, ensure_ascii=False).encode(), seconds, pricing.transcribe_cost(seconds)

        raw, cached = await self._metered("transcribe", key, meter, pricing.transcribe_cost(seconds), compute)
        obj = json.loads(raw)
        return Transcription(obj["text"].strip(), cached, obj.get("request_id"))

    async def translate(
        self, text: str, target: str, script: str = "native", meter: Meter | None = None
    ) -> Translation:
        key = self._key("translate", {"target": target, "script": script}, text.encode("utf-8"))

        async def compute() -> tuple[bytes, float, float]:
            translation, truncated, tokens, request_id = await self._translate_request(text, target, script)
            estimated = tokens is None
            if tokens is None:
                tokens = pricing.estimate_output_tokens(translation, target)
            blob = {
                "text": translation,
                "truncated": truncated,
                "output_tokens": tokens,
                "estimated": estimated,
                "request_id": request_id,
            }
            return json.dumps(blob, ensure_ascii=False).encode(), tokens, pricing.translate_cost(tokens)

        estimate = pricing.estimate_translate_cost(text, target)
        raw, cached = await self._metered("translate", key, meter, estimate, compute)
        obj = json.loads(raw)
        return Translation(
            obj["text"].strip(), obj["truncated"], obj["output_tokens"], obj["estimated"], cached, obj.get("request_id")
        )

    async def speak(
        self, text: str, voice: str, language: str, style: str | None, meter: Meter | None = None
    ) -> Speech:
        key = self._key("speak", {"voice": voice, "lang": language, "style": style}, text.encode("utf-8"))
        request_ids: list[str | None] = []

        async def compute() -> tuple[bytes, float, float]:
            instructions: dict[str, str] = {"lang": language}
            if style:
                instructions["style"] = style
            payload = {
                "model": MODEL_IDS["speak"],
                "input": text,
                "voice": voice,
                "instructions": json.dumps(instructions, ensure_ascii=False),
            }
            resp = await self._send("speak", "/v1/audio/speech", json=payload)
            audio = resp.content
            content_type = resp.headers.get("content-type", "")
            if not audio or "json" in content_type or "text/" in content_type or audio[:1] in (b"{", b"<"):
                raise self._bad_response("speak", f"expected audio, got {content_type or 'an empty body'}")
            request_ids.append(self._request_id(resp, None))
            return audio, len(text), pricing.speak_cost(len(text))

        audio, cached = await self._metered("speak", key, meter, pricing.speak_cost(len(text)), compute)
        return Speech(audio, cached, request_ids[0] if request_ids else None)

    async def ocr(self, image: bytes, mime: str, table_format: str, meter: Meter | None = None) -> OcrPage:
        key = self._key("ocr", {"table_format": table_format}, image)

        async def compute() -> tuple[bytes, float, float]:
            url = f"data:{mime};base64,{base64.b64encode(image).decode('ascii')}"
            payload = {
                "model": MODEL_IDS["ocr"],
                "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": url}}]}],
                "table_format": table_format,
            }
            resp = await self._send("ocr", "/v1/chat/completions", json=payload)
            body = self._json(resp, "ocr")
            try:
                content, _ = _chat_content(body)
            except ValueError as exc:
                raise self._bad_response("ocr", "the response has no message content") from exc
            blocks = body.get("blocks") if isinstance(body.get("blocks"), list) else []
            blob = {"markdown": content, "blocks": blocks, "request_id": self._request_id(resp, body)}
            return json.dumps(blob, ensure_ascii=False).encode(), 1, pricing.ocr_cost(1)

        raw, cached = await self._metered("ocr", key, meter, pricing.ocr_cost(1), compute)
        obj = json.loads(raw)
        return OcrPage(obj["markdown"], obj["blocks"], cached, obj.get("request_id"))

    # -- internals -------------------------------------------------------------

    def _key(self, capability: str, params: dict[str, Any], payload: bytes) -> str:
        meta = {"v": 1, "base": self.settings.base_url, "model": MODEL_IDS[capability], "params": params}
        digest = hashlib.sha256(json.dumps(meta, sort_keys=True).encode())
        digest.update(b"\x00")
        digest.update(payload)
        return digest.hexdigest()

    async def _metered(
        self,
        capability: str,
        key: str,
        meter: Meter | None,
        estimate: float,
        compute: Callable[[], Awaitable[tuple[bytes, float, float]]],
    ) -> tuple[bytes, bool]:
        async def run() -> bytes:
            reserved = meter.reserve(estimate) if meter else 0.0
            try:
                value, units, cost = await compute()
            except BaseException:
                if meter:
                    meter.release(reserved)
                raise
            if meter:
                meter.settle(capability, reserved, units, cost)
            return value

        value, cached = await self.cache.get_or_compute(key, run)
        if cached and meter:
            meter.hit(capability)
        return value, cached

    async def _translate_request(self, text: str, target: str, script: str) -> tuple[str, bool, int | None, str | None]:
        if not self._route_known:
            async with self._route_probe:
                if not self._route_known:  # this request is the probe; units queued behind it reuse the answer
                    found = await self._translate_native(text, target, script)
                    self._route_known = True
                    if found:
                        return found
        if not self._translate_via_chat and (found := await self._translate_native(text, target, script)):
            return found
        return await self._translate_chat(text, target, script)

    async def _translate_native(
        self, text: str, target: str, script: str
    ) -> tuple[str, bool, int | None, str | None] | None:
        """POST /translate. None if the gateway has no such route (auto mode): then chat completions from now on."""
        passthrough = frozenset({404}) if self.settings.translate_route == "auto" else frozenset()
        payload = {"text": text, "target_language": target, "script": script}
        resp = await self._send("translate", "/translate", json=payload, passthrough=passthrough)
        if resp.status_code == 404:
            log.info("POST /translate answered 404; using the chat-completions route for indic-translate.")
            self._translate_via_chat = True
            return None
        body = self._json(resp, "translate")
        translation = body.get("translation")
        if not isinstance(translation, str):
            raise self._bad_response("translate", "the response has no `translation` field")
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        tokens = _first_int(usage, "output_tokens", "completion_tokens")
        return translation, bool(body.get("truncated")), tokens, self._request_id(resp, body)

    async def _translate_chat(self, text: str, target: str, script: str) -> tuple[str, bool, int | None, str | None]:
        payload = {
            "model": MODEL_IDS["translate"],
            "messages": [{"role": "user", "content": text}],
            # Cookbook recipes use both spellings against the live gateway; send both.
            "target_language": target,
            "target_language_code": target,
            "script": script,
        }
        resp = await self._send("translate", "/v1/chat/completions", json=payload)
        body = self._json(resp, "translate")
        try:
            content, finish = _chat_content(body)
        except ValueError as exc:
            raise self._bad_response("translate", "the response has no message content") from exc
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        tokens = _first_int(usage, "completion_tokens", "output_tokens")
        return content, finish == "length" or bool(body.get("truncated")), tokens, self._request_id(resp, body)

    async def _send(
        self, capability: str, path: str, *, passthrough: frozenset[int] = frozenset(), **kwargs: Any
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.settings.key_for(capability)}"}
        limiter = self._limiters[capability]
        attempts = self.settings.max_attempts
        model = MODEL_IDS[capability]
        for attempt in range(1, attempts + 1):
            async with limiter.slot():
                self.requests[capability] += 1
                try:
                    resp = await self._http.post(path, headers=headers, **kwargs)
                except httpx.TimeoutException:
                    failure = ToolFailure(
                        ErrorCode.UPSTREAM_TIMEOUT,
                        f"{model} did not respond within {self.settings.http_timeout:.0f} s.",
                        hint="Try again later; inputs are already split into small requests.",
                    )
                except httpx.TransportError as exc:
                    failure = ToolFailure(
                        ErrorCode.UPSTREAM_UNAVAILABLE,
                        f"Could not reach {self.settings.base_url} ({type(exc).__name__}).",
                        hint="Check network access and BODHAN_BASE_URL.",
                    )
                else:
                    self._observe_limits(capability, resp)
                    if resp.status_code < 400 or resp.status_code in passthrough:
                        limiter.reward()
                        return resp
                    failure = self._failure(capability, resp)
                    if resp.status_code == 429:
                        limiter.penalize()
                        if (wait := failure.details.get("retry_after_seconds")) and wait <= MAX_RETRY_AFTER:
                            limiter.pause(wait)  # the gateway would refuse the other requests until then too
            if not failure.retryable or attempt >= attempts:
                raise failure
            delay = _backoff(attempt, failure.details.get("retry_after_seconds"))
            if delay is None:
                raise failure
            self.retries[capability] += 1
            log.info("%s: %s, retry %d/%d in %.1f s", model, failure.code.value, attempt, attempts - 1, delay)
            await asyncio.sleep(delay)
        raise AssertionError("unreachable")

    def _observe_limits(self, capability: str, resp: httpx.Response) -> None:
        for name in PARALLEL_LIMIT_HEADERS:
            raw = resp.headers.get(name)
            if raw and raw.strip().isdigit():
                self._limiters[capability].cap(int(raw.strip()))

    @staticmethod
    def _request_id(resp: httpx.Response, body: dict[str, Any] | None) -> str | None:
        rid = resp.headers.get("x-request-id")
        if not rid and body:
            rid = body.get("request_id") or body.get("id")
        return str(rid) if rid else None

    def _json(self, resp: httpx.Response, capability: str) -> dict[str, Any]:
        try:
            body = resp.json()
        except ValueError as exc:
            raise self._bad_response(capability, "the response is not JSON") from exc
        if not isinstance(body, dict):
            raise self._bad_response(capability, "the response is not a JSON object")
        return body

    @staticmethod
    def _bad_response(capability: str, why: str) -> ToolFailure:
        return ToolFailure(
            ErrorCode.UPSTREAM_BAD_RESPONSE,
            f"{MODEL_IDS[capability]} returned an unexpected response: {why}.",
            hint="This is usually transient; if it persists, check BODHAN_BASE_URL points at the Bodhan API.",
            retryable=False,
        )

    def _failure(self, capability: str, resp: httpx.Response) -> ToolFailure:
        status = resp.status_code
        model = MODEL_IDS[capability]
        message, upstream_code, request_id = "", None, resp.headers.get("x-request-id")
        try:
            body = resp.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                message = str(err.get("message") or "")
                upstream_code = err.get("code")
                request_id = request_id or err.get("request_id")
            elif isinstance(err, str):
                message = err
            elif "detail" in body:
                message = _detail_message(body["detail"])
        if not message:
            message = resp.text.strip()[:200] or resp.reason_phrase
        message = message[:300]
        details: dict[str, Any] = {"http_status": status, "request_id": request_id, "upstream_code": upstream_code}
        retry_after = resp.headers.get("retry-after")
        if retry_after:
            with contextlib.suppress(ValueError):
                details["retry_after_seconds"] = float(retry_after)
        key_env = KEY_ENV[capability]
        if status in (401, 403):
            return ToolFailure(
                ErrorCode.AUTH_FAILED,
                f"{model} rejected the API key (HTTP {status}: {message}).",
                hint=f"Check {key_env}; Bodhan issues a separate key per model.",
                details=details,
            )
        if status == 402:
            return ToolFailure(
                ErrorCode.UPSTREAM_REJECTED,
                f"{model} refused the request: the account is out of credit ({message}).",
                hint="Top up at https://console.bodhan.ai.",
                details=details,
            )
        if status == 404:
            return ToolFailure(
                ErrorCode.UPSTREAM_REJECTED,
                f"{model} endpoint not found (HTTP 404).",
                hint="Check BODHAN_BASE_URL (default https://api.bodhan.ai).",
                details=details,
            )
        if status in (408, 504):
            return ToolFailure(ErrorCode.UPSTREAM_TIMEOUT, f"{model} timed out (HTTP {status}).", details=details)
        if status == 413:
            return ToolFailure(
                ErrorCode.INPUT_TOO_LARGE,
                f"{model} rejected the request as too large (HTTP 413).",
                hint="This should not happen because inputs are split; please report it.",
                details=details,
            )
        if status == 429:
            return ToolFailure(
                ErrorCode.RATE_LIMITED,
                f"{model} is rate-limiting requests (HTTP 429: {message}).",
                hint="Wait and retry; the server already backs off and lowers its concurrency.",
                details=details,
            )
        if status >= 500:
            return ToolFailure(
                ErrorCode.UPSTREAM_UNAVAILABLE, f"{model} failed (HTTP {status}: {message}).", details=details
            )
        return ToolFailure(
            ErrorCode.UPSTREAM_REJECTED,
            f"{model} rejected the request (HTTP {status}: {message}).",
            hint="Check the arguments, e.g. the language code, against list_capabilities.",
            details=details,
        )
