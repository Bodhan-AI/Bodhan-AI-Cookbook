# What this file does, in plain English
#
# A standalone CLI helper script (`python backend/openrouter_credits.py`), not called by the pipeline. It checks how
# much credit remains on the OpenRouter account and how much the configured API key has spent.
#
# Why: OpenRouter powers the LLM steps in the pipeline—cut checking and short-segment joining (`cuts.py`), transcript
# cleanup (`asr.py`), translation review (`review.py`), and voice-sample sentence generation (`samples.py`). Running
# this script lets you verify the account balance and key quota before starting a batch of runs.
#
# How the functions work and why:
# - `get(path, key)`: Sends an authenticated `GET` request to `https://openrouter.ai/api/v1/<path>` and returns the
#   response's `"data"` dictionary (or prints the HTTP/network error and returns `None`).
# - `main()`: Loads the OpenRouter key via `review.api_key()` (reusing the exact same `OPENROUTER_API_KEY` /
#   `bodhan.txt` lookup as the pipeline), calls `get("credits", key)` to print account-wide `total_credits`,
#   `total_usage`, and remaining balance, and calls `get("key", key)` to print this specific key's `usage`, `limit`,
#   `limit_remaining`, and free-tier status.

"""Prints the OpenRouter credit balance and this key's usage. Uses the same key as the translation check
(env OPENROUTER_API_KEY, else the "openrouter:<key>" line in bodhan.txt).

    python backend/openrouter_credits.py"""

import sys

import requests

try:
    from . import review
except ImportError:
    import review

BASE = "https://openrouter.ai/api/v1"


def get(path: str, key: str) -> dict | None:
    """The response's "data", or None (with the error printed) if the request fails."""
    try:
        res = requests.get(f"{BASE}/{path}", headers={"Authorization": f"Bearer {key}"}, timeout=30)
    except requests.RequestException as exc:
        print(f"{path}: request failed: {exc}")
        return None
    if res.status_code != 200:
        print(f"{path}: OpenRouter {res.status_code}: {res.text[:300]}")
        return None
    return res.json().get("data") or {}


def main() -> int:
    try:
        key = review.api_key()
    except RuntimeError as exc:
        print(exc)
        return 1

    credits = get("credits", key)  # account: credits bought and used
    if credits is not None:
        total, used = credits.get("total_credits") or 0, credits.get("total_usage") or 0
        print(f"Account credits: ${total:.4f} bought, ${used:.4f} used, ${total - used:.4f} left")

    info = get("key", key)  # this key: its own usage and limit
    if info is not None:
        limit = info.get("limit")
        print(f"This key ({info.get('label') or 'no label'}): ${info.get('usage') or 0:.4f} used, "
              + (f"limit ${limit:.4f}, ${info.get('limit_remaining') or 0:.4f} remaining" if limit is not None else "no limit")
              + (", free tier" if info.get("is_free_tier") else ""))

    return 0 if credits is not None or info is not None else 1


if __name__ == "__main__":
    sys.exit(main())
