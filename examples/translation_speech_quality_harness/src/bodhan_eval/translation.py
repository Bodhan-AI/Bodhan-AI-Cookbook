from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import time
import requests
from .budget import require_live_call


BODHAN_URL = "https://api.bodhan.ai"
MAX_OUTPUT_TOKENS = 256
TRANSLATION_ESTIMATE_INR = (
    Decimal(MAX_OUTPUT_TOKENS) * Decimal("0.20") / Decimal("10000")
)
TRANSLATION_MIN_INTERVAL = 5.0
_next_translation_request = 0.0


def _post_translation(route: str, headers: dict, payload: dict):
    global _next_translation_request

    for attempt in range(3):
        wait = _next_translation_request - time.monotonic()
        if wait > 60:
            raise ValueError("Indic-Translate requested a cooldown longer than 60 seconds.")
        if wait > 0:
            time.sleep(wait)

        require_live_call(f"Indic-Translate {route}", TRANSLATION_ESTIMATE_INR)
        _next_translation_request = time.monotonic() + TRANSLATION_MIN_INTERVAL

        response = requests.post(
            BODHAN_URL + route,
            headers=headers,
            json=payload,
            timeout=60,
        )
        if response.status_code != 429:
            return response

        retry_after = response.headers.get("Retry-After", "").strip()
        delay = int(retry_after) if retry_after.isdigit() else 10 * (2 ** attempt)
        _next_translation_request = max(
            _next_translation_request,
            time.monotonic() + delay,
        )

    return response


def _request_translation(text: str, target_language: str) -> str:
    key = os.environ.get("BODHAN_TRANSLATE_KEY", "").strip()
    if not key:
        raise ValueError("BODHAN_TRANSLATE_KEY is missing.")

    headers = {"Authorization": f"Bearer {key}"}
    route = "/translate"

    try:
        response = _post_translation(route, headers, {
            "text": text,
            "target_language": target_language,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
        })

        if response.status_code == 404:
            route = "/v1/chat/completions"
            response = _post_translation(route, headers, {
                "model": "indic-translate",
                "messages": [{"role": "user", "content": text}],
                "target_language_code": target_language,
                "max_output_tokens": MAX_OUTPUT_TOKENS,
            })
    except requests.RequestException as exc:
        raise ValueError(
            f"Indic-Translate request to {route} failed: {type(exc).__name__}."
        ) from exc

    if not response.ok:
        raise ValueError(f"Indic-Translate {route} returned HTTP {response.status_code}.")

    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("Indic-Translate returned invalid JSON.") from exc

    if not isinstance(payload, dict):
        raise ValueError("Indic-Translate returned an unexpected response.")

    if route == "/translate":
        if payload.get("truncated"):
            raise ValueError("Indic-Translate returned a truncated translation.")
        translation = payload.get("translation")
    else:
        try:
            choice = payload["choices"][0]
            translation = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("Indic-Translate returned an unexpected chat response.") from exc

        if choice.get("finish_reason") == "length":
            raise ValueError("Indic-Translate returned a truncated translation.")

    if not isinstance(translation, str) or not translation.strip():
        raise ValueError("Indic-Translate returned no usable translation.")

    return translation.strip()


def translate_text(text: str, target_language: str) -> str:
    cache_dir = Path(".cache") / "bodhan_eval" / "translations"
    request = {
        "version": 1,
        "provider": BODHAN_URL,
        "model": "indic-translate",
        "text": text,
        "target_language": target_language,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
    }
    cache_key = hashlib.sha256(
        json.dumps(request, sort_keys=True).encode("utf-8")
    ).hexdigest()
    cache_file = cache_dir / f"{cache_key}.json"

    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cached = None

    if isinstance(cached, str) and cached.strip():
        return cached

    translation = _request_translation(text, target_language)

    temporary_path = None
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=cache_dir, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(translation, temporary, ensure_ascii=False)
        temporary_path.replace(cache_file)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return translation