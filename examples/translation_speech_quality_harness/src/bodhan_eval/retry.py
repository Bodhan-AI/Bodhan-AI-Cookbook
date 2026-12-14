from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time
from typing import Callable

import requests


MAX_RETRY_WAIT_SECONDS = 60


def _retry_delay(
    response,
    attempt: int,
    *,
    now: Callable[[], datetime],
) -> float | None:
    retry_after = response.headers.get("Retry-After", "").strip()
    if retry_after:
        if retry_after.isdigit():
            delay = float(int(retry_after))
        else:
            try:
                target = parsedate_to_datetime(retry_after)
            except (TypeError, ValueError):
                delay = float(2 ** attempt)
            else:
                if target.tzinfo is None:
                    target = target.replace(tzinfo=timezone.utc)
                delay = max(0.0, (target - now()).total_seconds())
    else:
        delay = float(2 ** attempt)

    if delay > MAX_RETRY_WAIT_SECONDS:
        return None
    return delay


def post_with_backoff(
    send_request: Callable[[], object],
    before_attempt: Callable[[], None],
    *,
    sleep: Callable[[float], None] | None = None,
    now: Callable[[], datetime] | None = None,
    max_attempts: int = 3,
):
    """Run before_attempt before every send. Inject sleep for offline tests."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1.")

    if sleep is None:
        sleep = time.sleep
    if now is None:
        now = lambda: datetime.now(timezone.utc)

    last_response = None
    for attempt in range(max_attempts):
        before_attempt()
        try:
            response = send_request()
        except requests.exceptions.SSLError:
            raise
        except (requests.Timeout, requests.ConnectionError):
            if attempt == max_attempts - 1:
                raise
            delay = float(2 ** attempt)
            if delay > MAX_RETRY_WAIT_SECONDS:
                raise
            sleep(delay)
            continue

        last_response = response
        status = getattr(response, "status_code", None)
        is_transient = status == 429 or (isinstance(status, int) and 500 <= status < 600)
        if not is_transient or attempt == max_attempts - 1:
            return response

        delay = _retry_delay(response, attempt, now=now)
        if delay is None:
            return response
        if delay > 0:
            sleep(delay)

    return last_response
