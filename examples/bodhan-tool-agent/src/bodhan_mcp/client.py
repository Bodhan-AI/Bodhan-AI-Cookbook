"""OpenAI-compatible async HTTP client for Bodhan's four hosted Indic models.

Base URL: https://api.bodhan.ai/v1
Keys: one Bearer token per model (BODHAN_TRANSCRIBE_KEY / TRANSLATE / SPEAK / OCR).

Every paid call:
  SHA-256 disk cache (`.bodhan_cache/`) -> semaphore (max 3 concurrent)
  -> up to 3 attempts with exponential backoff -> INR cost recorded.

Prices (INR, console.bodhan.ai):
  indic-transcribe  ₹0.10 / input audio minute
  indic-translate   ₹0.20 / 10,000 output tokens
  indic-speak       ₹6.00 / 10,000 input characters
  indic-ocr         ₹0.20 / image
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

BODHAN_BASE_URL = "https://api.bodhan.ai/v1"

MODEL_TRANSCRIBE = "indic-transcribe"
MODEL_TRANSLATE = "indic-translate"
MODEL_SPEAK = "indic-speak"
MODEL_OCR = "indic-ocr"

KEY_ENV = {
    MODEL_TRANSCRIBE: "BODHAN_TRANSCRIBE_KEY",
    MODEL_TRANSLATE: "BODHAN_TRANSLATE_KEY",
    MODEL_SPEAK: "BODHAN_SPEAK_KEY",
    MODEL_OCR: "BODHAN_OCR_KEY",
}

PRICE_TRANSCRIBE_PER_MIN = 0.10
PRICE_TRANSLATE_PER_10K_OUT_TOKENS = 0.20
PRICE_SPEAK_PER_10K_CHARS = 6.0
PRICE_OCR_PER_IMAGE = 0.20

MAX_ATTEMPTS = 3
MAX_CONCURRENCY = 3
CACHE_DIR_NAME = ".bodhan_cache"
BACKOFF_BASE = 1.0


def price_transcribe(seconds: float) -> float:
    return math.ceil(max(seconds, 0.0)) / 60.0 * PRICE_TRANSCRIBE_PER_MIN


def price_translate(output_tokens: int) -> float:
    return max(output_tokens, 0) / 10_000 * PRICE_TRANSLATE_PER_10K_OUT_TOKENS


def price_speak(chars: int) -> float:
    return max(chars, 0) / 10_000 * PRICE_SPEAK_PER_10K_CHARS


def price_ocr(images: int = 1) -> float:
    return images * PRICE_OCR_PER_IMAGE


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def cache_key(model: str, payload_hash: str, params: dict[str, Any]) -> str:
    blob = json.dumps({"model": model, "input": payload_hash, "params": params}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()


@dataclass
class CallInfo:
    model: str
    cost_inr: float
    cache: str  # hit | miss
    attempts: int
    latency_s: float


@dataclass
class CostLedger:
    billed: float = 0.0
    by_model: dict[str, float] = field(default_factory=dict)
    calls: int = 0
    cache_hits: int = 0

    def record(self, model: str, amount: float) -> None:
        self.billed += amount
        self.by_model[model] = self.by_model.get(model, 0.0) + amount
        self.calls += 1

    def summary(self) -> dict[str, Any]:
        return {
            "billed_inr": round(self.billed, 5),
            "by_model_inr": {k: round(v, 5) for k, v in sorted(self.by_model.items())},
            "calls": self.calls,
            "cache_hits": self.cache_hits,
        }


class DiskCache:
    """Content-addressed SHA-256 disk cache under `.bodhan_cache/`."""

    def __init__(self, directory: Path | None = None):
        self.dir = (directory or Path.cwd() / CACHE_DIR_NAME).resolve()
        self.memory: dict[str, tuple[dict, bytes | None]] = {}
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            probe = self.dir / f".write_test_{os.getpid()}"
            probe.write_bytes(b"ok")
            probe.unlink()
            self.usable = True
        except OSError:
            self.usable = False

    def get(self, key: str) -> tuple[dict, bytes | None] | None:
        if key in self.memory:
            return self.memory[key]
        if not self.usable:
            return None
        meta_path = self.dir / f"{key}.json"
        bin_path = self.dir / f"{key}.bin"
        if not meta_path.is_file():
            return None
        try:
            entry = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(entry, dict) or entry.get("key") != key or not isinstance(entry.get("meta"), dict):
                return None
            blob = None
            if entry.get("has_blob"):
                blob = bin_path.read_bytes()
                if entry.get("blob_sha256") and sha256_bytes(blob) != entry["blob_sha256"]:
                    return None
            self.memory[key] = (entry["meta"], blob)
            return entry["meta"], blob
        except (OSError, ValueError, UnicodeDecodeError):
            return None

    def put(self, key: str, meta: dict, blob: bytes | None = None) -> None:
        self.memory[key] = (meta, blob)
        if not self.usable:
            return
        try:
            if blob is not None:
                tmp_bin = self.dir / f"{key}.bin.tmp{os.getpid()}"
                tmp_bin.write_bytes(blob)
                os.replace(tmp_bin, self.dir / f"{key}.bin")
            entry = {
                "key": key,
                "meta": meta,
                "has_blob": blob is not None,
                "blob_sha256": sha256_bytes(blob) if blob is not None else None,
            }
            tmp = self.dir / f"{key}.json.tmp{os.getpid()}"
            tmp.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.dir / f"{key}.json")
        except OSError:
            pass


class BodhanError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        hint: str | None = None,
        details: dict | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.hint = hint
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"code": self.code, "message": self.message, "retryable": self.retryable}
        if self.hint:
            d["hint"] = self.hint
        if self.details:
            d["details"] = self.details
        return d


class BodhanClient:
    """Async OpenAI-compatible HTTP client with per-model keys, disk cache, retries and concurrency limit."""

    def __init__(
        self,
        *,
        cache_dir: Path | None = None,
        timeout: float = 60.0,
        max_attempts: int = MAX_ATTEMPTS,
        concurrency: int = MAX_CONCURRENCY,
        base_url: str = BODHAN_BASE_URL,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_attempts = max(1, max_attempts)
        self.cache = DiskCache(cache_dir)
        self.ledger = CostLedger()
        self._sem = asyncio.Semaphore(max(1, concurrency))
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)))

    def _api_key(self, model: str) -> str:
        env = KEY_ENV[model]
        value = (os.environ.get(env) or "").strip()
        if not value:
            raise BodhanError(
                "missing_credentials",
                f"{env} is not set, so {model} cannot be called.",
                hint=f"Set {env} in .env (per-model key from console.bodhan.ai).",
            )
        return value

    def _headers(self, model: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key(model)}"}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _call(
        self,
        model: str,
        params: dict[str, Any],
        payload: bytes,
        send: Callable[[], Awaitable[httpx.Response]],
        parse: Callable[[httpx.Response], tuple[dict, bytes | None]],
        cost_of: Callable[[dict], float],
    ) -> tuple[dict, bytes | None, CallInfo]:
        key = cache_key(model, sha256_bytes(payload), params)
        hit = self.cache.get(key)
        if hit is not None:
            self.ledger.cache_hits += 1
            meta, blob = hit
            return meta, blob, CallInfo(model, 0.0, "hit", 0, 0.0)

        last_err: BodhanError | None = None
        started = time.monotonic()
        for attempt in range(1, self.max_attempts + 1):
            try:
                async with self._sem:
                    resp = await send()
                if resp.status_code >= 400:
                    raise self._classify(model, resp)
                try:
                    meta, blob = parse(resp)
                except BodhanError:
                    raise
                except Exception as exc:
                    raise BodhanError(
                        "upstream_unavailable",
                        f"{model} returned an unreadable response: {exc}",
                        retryable=True,
                    ) from exc
                cost = float(cost_of(meta))
                self.ledger.record(model, cost)
                self.cache.put(key, meta, blob)
                return meta, blob, CallInfo(model, round(cost, 5), "miss", attempt, round(time.monotonic() - started, 3))
            except BodhanError as exc:
                last_err = exc
                if not exc.retryable or attempt >= self.max_attempts:
                    raise
                wait = BACKOFF_BASE * (2 ** (attempt - 1)) + random.uniform(0, 0.25)
                await asyncio.sleep(min(wait, 30.0))
            except httpx.TimeoutException as exc:
                last_err = BodhanError(
                    "upstream_timeout",
                    f"{model} did not answer within {self.timeout:.0f}s.",
                    retryable=True,
                    hint="Retry later or with a smaller input.",
                )
                if attempt >= self.max_attempts:
                    raise last_err from exc
                await asyncio.sleep(BACKOFF_BASE * (2 ** (attempt - 1)))
            except httpx.HTTPError as exc:
                last_err = BodhanError(
                    "upstream_unavailable",
                    f"Transport error talking to {model}: {type(exc).__name__}.",
                    retryable=True,
                )
                if attempt >= self.max_attempts:
                    raise last_err from exc
                await asyncio.sleep(BACKOFF_BASE * (2 ** (attempt - 1)))
        assert last_err is not None
        raise last_err

    def _classify(self, model: str, resp: httpx.Response) -> BodhanError:
        status = resp.status_code
        try:
            body = resp.json()
        except ValueError:
            body = {}
        err = body.get("error") if isinstance(body, dict) else None
        msg = (
            (err.get("message") if isinstance(err, dict) else None)
            or (body.get("detail") if isinstance(body, dict) else None)
            or resp.text[:300]
        )
        msg = str(msg)[:500]
        low = msg.lower()
        if status == 429:
            if any(w in low for w in ("credit", "balance", "insufficient", "quota", "budget", "top up", "top-up")):
                return BodhanError(
                    "credit_exhausted",
                    f"Bodhan account credit is exhausted for {model}: {msg}",
                    hint="Top up credit in the Bodhan console; retrying will not help.",
                )
            return BodhanError("rate_limited", f"{model} rate limit hit: {msg}", retryable=True, hint="Back off and retry.")
        if status in (401, 403):
            return BodhanError(
                "auth_failed",
                f"{model} rejected the API key ({status}): {msg}",
                hint=f"Check {KEY_ENV[model]}; keys are per model.",
            )
        if status >= 500:
            return BodhanError(
                "upstream_unavailable",
                f"{model} server error {status}: {msg}",
                retryable=True,
                hint="Transient upstream failure; retried with backoff.",
            )
        if "unsupported language" in low or "unsupported_language" in low:
            return BodhanError("unsupported_language", f"{model}: {msg}")
        return BodhanError("upstream_rejected", f"{model} rejected the request ({status}): {msg}")

    # ----------------------------------------------------------------- models

    async def transcribe(self, wav: bytes, seconds: float, language: str | None = None) -> tuple[dict, CallInfo]:
        params = {"language": language or "auto"}

        async def send() -> httpx.Response:
            data: dict[str, str] = {"model": MODEL_TRANSCRIBE}
            if language:
                data["language"] = language
            return await self._http.post(
                f"{self.base_url}/audio/transcriptions",
                headers=self._headers(MODEL_TRANSCRIBE),
                data=data,
                files={"file": ("audio.wav", wav, "audio/wav")},
            )

        def parse(resp: httpx.Response) -> tuple[dict, None]:
            body = resp.json()
            if not isinstance(body, dict) or "text" not in body:
                raise BodhanError("empty_result", "indic-transcribe returned no text.", retryable=True)
            return {"text": str(body.get("text") or ""), "seconds": seconds}, None

        meta, _, info = await self._call(
            MODEL_TRANSCRIBE, params, wav, send, parse, lambda m: price_transcribe(m["seconds"])
        )
        return meta, info

    async def translate(
        self,
        text: str,
        source_lang: str,
        target_lang: str,
        *,
        script: str = "native",
    ) -> tuple[dict, CallInfo]:
        # Indic scripts can take several tokens per source word; keep a conservative cap.
        budget_tokens = min(8192, max(256, int(len(text) * 1.5) + 64))
        params = {
            "source_language": source_lang,
            "target_language": target_lang,
            "script": script,
            "max_output_tokens": budget_tokens,
        }
        payload = text.encode("utf-8")

        async def send() -> httpx.Response:
            # Always send target_language (omitting it silently defaults to Hindi).
            body: dict[str, Any] = {
                "model": MODEL_TRANSLATE,
                "messages": [{"role": "user", "content": text}],
                "target_language": target_lang,
                "max_output_tokens": budget_tokens,
            }
            if script != "native":
                body["script"] = script
            if source_lang and source_lang not in ("auto", ""):
                body["source_language"] = source_lang
            return await self._http.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(MODEL_TRANSLATE),
                json=body,
            )

        def parse(resp: httpx.Response) -> tuple[dict, None]:
            body = resp.json()
            choice = body["choices"][0]
            out = choice["message"]["content"] or ""
            finish = choice.get("finish_reason")
            usage = body.get("usage") or {}
            return {
                "translation": out,
                "finish_reason": finish,
                "truncated": finish == "length",
                "complete": finish != "length",
                "completion_tokens": usage.get("completion_tokens"),
                "budget_tokens": budget_tokens,
                **({"cost_basis": "bounded_estimate"} if usage.get("completion_tokens") is None else {}),
            }, None

        def cost(m: dict) -> float:
            toks = m.get("completion_tokens")
            return price_translate(int(toks) if toks is not None else m["budget_tokens"])

        meta, _, info = await self._call(MODEL_TRANSLATE, params, payload, send, parse, cost)
        return meta, info

    async def speak(self, text: str, voice: str, lang: str, style: str | None = None) -> tuple[bytes, CallInfo]:
        instructions: dict[str, str] = {"lang": lang}
        if style:
            instructions["style"] = style
        params = {"voice": voice, "instructions": instructions}
        payload = text.encode("utf-8")

        async def send() -> httpx.Response:
            return await self._http.post(
                f"{self.base_url}/audio/speech",
                headers=self._headers(MODEL_SPEAK),
                json={
                    "model": MODEL_SPEAK,
                    "input": text,
                    "voice": voice,
                    "instructions": json.dumps(instructions, ensure_ascii=False),
                },
            )

        def parse(resp: httpx.Response) -> tuple[dict, bytes]:
            data = resp.content
            fmt = sniff_audio(data)
            if fmt is None or len(data) < 100:
                raise BodhanError("empty_result", f"indic-speak returned {len(data)} bytes that are not audio.", retryable=True)
            return {"format": fmt, "chars": len(text)}, data

        meta, blob, info = await self._call(
            MODEL_SPEAK, params, payload, send, parse, lambda m: price_speak(m["chars"])
        )
        assert blob is not None
        return blob, info

    async def ocr(
        self,
        image: bytes,
        mime: str = "image/png",
        *,
        table_format: str = "markdown",
        max_tokens: int = 2048,
    ) -> tuple[dict, CallInfo]:
        params = {"table_format": table_format, "max_tokens": max_tokens}

        async def send() -> httpx.Response:
            url = f"data:{mime};base64," + base64.b64encode(image).decode("ascii")
            body = {
                "model": MODEL_OCR,
                "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": url}}]}],
                "table_format": table_format,
                "max_tokens": max_tokens,
            }
            return await self._http.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(MODEL_OCR),
                json=body,
            )

        def parse(resp: httpx.Response) -> tuple[dict, None]:
            body = resp.json()
            choice = body["choices"][0]
            blocks = [
                {k: b.get(k) for k in ("order", "label", "type", "bbox_xyxy", "conf", "text")}
                for b in body.get("blocks") or []
            ]
            finish = choice.get("finish_reason")
            return {
                "markdown": choice["message"]["content"] or "",
                "finish_reason": finish,
                "blocks": blocks,
                "complete": finish != "length",
            }, None

        meta, _, info = await self._call(MODEL_OCR, params, image, send, parse, lambda _m: price_ocr(1))
        return meta, info


def sniff_audio(data: bytes) -> str | None:
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "mp3"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"fLaC":
        return "flac"
    return None


def load_env_file(explicit: str | Path | None = None) -> None:
    """Load allowed secrets from .env without overriding the process environment."""
    try:
        from dotenv import dotenv_values
    except ImportError:  # pragma: no cover
        return
    allowed = (*KEY_ENV.values(), "LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")
    path = Path(explicit) if explicit else Path.cwd() / ".env"
    if not path.is_file():
        return
    for key, value in dotenv_values(path).items():
        if key in allowed and value and not os.environ.get(key):
            os.environ[key] = value
