import asyncio
from collections.abc import Callable

import httpx

from ..cache import Cache

MAX_ATTEMPTS = 6
MAX_BACKOFF_S = 60.0
_RETRYABLE = {408, 409, 425, 429, 500, 502, 503, 504}


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    """Retry-After if the provider sent one, else exponential backoff; always bounded."""
    if response is not None:
        header = response.headers.get("retry-after")
        if header:
            try:
                return min(MAX_BACKOFF_S, max(0.0, float(header)))
            except ValueError:
                pass
    return min(MAX_BACKOFF_S, 2.0 ** (attempt + 1))


class LLMClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        cache: Cache,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], object] | None = None,
        max_attempts: int = MAX_ATTEMPTS,
    ):
        if not base_url:
            raise ValueError("LLM_BASE_URL is required")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.cache = cache
        self.sleep = sleep or asyncio.sleep
        self.max_attempts = max(1, max_attempts)
        self.http = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=60,
            transport=transport,
        )

    async def __aenter__(self) -> "LLMClient":
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.http.aclose()

    async def chat(self, system: str, user: str, temperature: float = 0.0) -> str:
        """One chat completion. Rate limits (429), 5xx and transport errors are retried with
        backoff; other 4xx (bad key, bad model) fail immediately. Free-tier providers rate-limit
        a sequential judge, so without this most candidates came back unavailable."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
        }
        response: httpx.Response | None = None
        for attempt in range(self.max_attempts):
            last = attempt == self.max_attempts - 1
            try:
                response = await self.http.post(
                    "/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=payload,
                )
            except httpx.TransportError:
                if last:
                    raise
                await self.sleep(_retry_delay(None, attempt))
                continue
            if response.status_code in _RETRYABLE and not last:
                await self.sleep(_retry_delay(response, attempt))
                continue
            break
        assert response is not None
        response.raise_for_status()
        body = response.json()
        choices = body.get("choices") if isinstance(body, dict) else None
        choice = choices[0] if isinstance(choices, list) and choices else None
        message = choice.get("message") if isinstance(choice, dict) else None
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str):
            raise ValueError("LLM response did not contain a string message.")
        return text
