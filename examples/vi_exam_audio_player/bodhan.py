"""Minimal Bodhan client shared by every stage.

Bodhan issues one key per model, so each call names the model's key:
BODHAN_<NAME>_API_KEY (e.g. BODHAN_OCR_API_KEY), falling back to BODHAN_API_KEY.
"""

import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")
BASE_URL = os.environ.get("BODHAN_BASE_URL", "https://api.bodhan.ai").rstrip("/")
RETRY_STATUS = {429, 500, 502, 503, 504}
ATTEMPTS = 3
RATE_LIMIT_WAITS = 30  # a model-wide rate limit can refuse for over 100 s
RATE_LIMIT_PAUSE = 10  # seconds, when a rate-limit 429 has no Retry-After (indic-transcribe: about 17 requests/min)


class BodhanError(RuntimeError):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def _key(name: str) -> str:
    key = os.environ.get(f"BODHAN_{name}_API_KEY") or os.environ.get("BODHAN_API_KEY")
    if not key:
        raise RuntimeError(f"No Bodhan key: set BODHAN_{name}_API_KEY or BODHAN_API_KEY in .env")
    return key


def _error(resp: requests.Response) -> str:
    try:
        data = resp.json()
        err = data.get("error") or {"message": data.get("detail")}  # rate limits answer {"detail": "..."}
        return f"{resp.status_code} {err.get('code') or err.get('type') or ''}: {err.get('message')}".replace("  ", " ")
    except (ValueError, AttributeError):
        return f"{resp.status_code}: {resp.text[:200]}"


def post(key_name: str, path: str, **kw) -> requests.Response:
    """POST to Bodhan.

    A rate-limit 429 with Retry-After is waited out as told (up to RATE_LIMIT_WAITS times): indic-speak allows
    about two quick requests, then asks for 5 s. Without Retry-After it waits RATE_LIMIT_PAUSE. Other 429/5xx and network errors back off, at most 3 attempts.
    """
    headers = {"Authorization": f"Bearer {_key(key_name)}"}
    attempt = waits = 0
    while True:
        try:
            resp = requests.post(BASE_URL + path, headers=headers, timeout=180, **kw)
        except (requests.ConnectionError, requests.Timeout):
            attempt += 1
            if attempt >= ATTEMPTS:
                raise
            time.sleep(2**attempt)
            continue
        if resp.ok:
            return resp
        text = resp.text.lower()
        retry_after = resp.headers.get("retry-after", "")
        rate_limited = retry_after.isdigit() or "rate limit" in text  # indic-transcribe sends no Retry-After
        if resp.status_code == 429 and rate_limited and "budget" not in text and waits < RATE_LIMIT_WAITS:
            waits += 1
            time.sleep(int(retry_after) if retry_after.isdigit() else RATE_LIMIT_PAUSE)
            continue
        # Retrying can't fix these: a spent budget (429) or a page OCR can't read (502 "not transcribed").
        attempt += 1
        hopeless = "budget" in text or "not transcribed" in text
        if resp.status_code not in RETRY_STATUS or hopeless or attempt >= ATTEMPTS:
            raise BodhanError(f"Bodhan {path} failed: {_error(resp)}", resp.status_code)
        time.sleep(2**attempt)
