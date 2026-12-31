import httpx
import pytest
from bodhan_eval.cache import Cache
from bodhan_eval.client.llm import LLMClient

OK = {"choices": [{"message": {"content": "hello"}}]}


def _client(handler, tmp_path, attempts=6):
    delays: list[float] = []

    async def sleep(seconds):
        delays.append(seconds)

    client = LLMClient("https://llm.test/v1", "m", "k", Cache(tmp_path),
                       transport=httpx.MockTransport(handler), sleep=sleep, max_attempts=attempts)
    return client, delays


@pytest.mark.asyncio
async def test_rate_limit_is_retried_honouring_retry_after(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429, headers={"retry-after": "7"}, json={"error": "slow down"})
        return httpx.Response(200, json=OK)

    client, delays = _client(handler, tmp_path)
    assert await client.chat("s", "u") == "hello"
    assert len(calls) == 3 and delays == [7.0, 7.0]


@pytest.mark.asyncio
async def test_backoff_is_exponential_and_bounded_without_retry_after(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503) if len(calls) < 5 else httpx.Response(200, json=OK)

    client, delays = _client(handler, tmp_path)
    await client.chat("s", "u")
    assert delays == [2.0, 4.0, 8.0, 16.0]


@pytest.mark.asyncio
async def test_client_errors_are_not_retried(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401, json={"error": "bad key"})

    client, delays = _client(handler, tmp_path)
    with pytest.raises(httpx.HTTPStatusError):
        await client.chat("s", "u")
    assert len(calls) == 1 and delays == []


@pytest.mark.asyncio
async def test_gives_up_after_max_attempts_and_raises(tmp_path):
    client, delays = _client(lambda request: httpx.Response(429), tmp_path, attempts=3)
    with pytest.raises(httpx.HTTPStatusError):
        await client.chat("s", "u")
    assert len(delays) == 2


@pytest.mark.asyncio
async def test_transport_errors_are_retried(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json=OK)

    client, delays = _client(handler, tmp_path)
    assert await client.chat("s", "u") == "hello"
    assert delays == [2.0]


@pytest.mark.asyncio
async def test_circuit_opens_after_repeated_exhaustion_and_stops_sending(tmp_path):
    from bodhan_eval.client.llm import CIRCUIT_OPEN_AFTER, RateLimitCircuitOpen

    sent = []

    def handler(request):
        sent.append(1)
        return httpx.Response(429)

    client, delays = _client(handler, tmp_path, attempts=2)
    for _ in range(CIRCUIT_OPEN_AFTER):
        with pytest.raises(httpx.HTTPStatusError):
            await client.chat("s", "u")
    before = len(sent)
    with pytest.raises(RateLimitCircuitOpen):
        await client.chat("s", "u")
    assert len(sent) == before  # no request, no wait


@pytest.mark.asyncio
async def test_success_resets_the_streak(tmp_path):
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        return httpx.Response(200, json=OK) if state["n"] % 2 == 0 else httpx.Response(429)

    client, _ = _client(handler, tmp_path, attempts=2)
    for _ in range(6):
        assert await client.chat("s", "u") == "hello"
    assert client.exhausted_streak == 0
