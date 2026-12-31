import hashlib
import json
import os
import struct
import tempfile
import unittest
import wave
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import requests

from bodhan_eval.budget import BudgetExceeded, budget_summary, configure_budget, require_live_call
from bodhan_eval.judge import judge_translation
from bodhan_eval.retry import post_with_backoff
from bodhan_eval.synthesis import SPEAK_URL, VOICE, synthesize_wav
from bodhan_eval.transcription import TRANSCRIBE_URL, transcribe_wav


class FakeResponse:
    def __init__(self, status_code: int, *, headers=None, content=b"", payload=None):
        self.status_code = status_code
        self.headers = headers or {}
        self.content = content
        self._payload = payload

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 300

    def json(self):
        return self._payload


def make_wav_bytes(samples: list[int] | None = None) -> bytes:
    if samples is None:
        samples = [100] * 1000
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp:
        path = Path(temp.name)
    try:
        with wave.open(str(path), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(1000)
            audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        return path.read_bytes()
    finally:
        path.unlink(missing_ok=True)


class RetryHelperTests(unittest.TestCase):
    def setUp(self):
        configure_budget(None)

    def test_429_then_200_honors_retry_after(self):
        responses = [
            FakeResponse(429, headers={"Retry-After": "7"}),
            FakeResponse(200),
        ]
        waits = []
        guard_calls = 0

        def before_attempt():
            nonlocal guard_calls
            guard_calls += 1

        response = post_with_backoff(
            lambda: responses.pop(0),
            before_attempt,
            sleep=waits.append,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(guard_calls, 2)
        self.assertEqual(waits, [7])

    def test_503_then_200_uses_backoff(self):
        responses = [FakeResponse(503), FakeResponse(200)]
        waits = []
        attempts = 0

        def send():
            nonlocal attempts
            attempts += 1
            return responses.pop(0)

        response = post_with_backoff(send, lambda: None, sleep=waits.append)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(attempts, 2)
        self.assertEqual(len(waits), 1)
        self.assertGreater(waits[0], 0)

    def test_three_consecutive_503_stops_at_three_attempts(self):
        waits = []
        attempts = 0

        def send():
            nonlocal attempts
            attempts += 1
            return FakeResponse(503)

        response = post_with_backoff(send, lambda: None, sleep=waits.append)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(attempts, 3)
        self.assertEqual(len(waits), 2)

    def test_permanent_401_does_not_retry(self):
        waits = []
        attempts = 0

        def send():
            nonlocal attempts
            attempts += 1
            return FakeResponse(401)

        response = post_with_backoff(send, lambda: None, sleep=waits.append)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(attempts, 1)
        self.assertEqual(waits, [])

    def test_budget_blocks_retry_before_second_http_call(self):
        configure_budget(0.01)
        waits = []
        http_calls = 0

        def send():
            nonlocal http_calls
            http_calls += 1
            return FakeResponse(503)

        with self.assertRaises(BudgetExceeded):
            post_with_backoff(
                send,
                lambda: require_live_call("Indic-Speak", Decimal("0.006")),
                sleep=waits.append,
            )

        self.assertEqual(http_calls, 1)
        self.assertEqual(waits, [1])
        self.assertEqual(budget_summary()["calls_skipped"], 1)

    def test_timeout_then_success_retries_once(self):
        waits = []
        attempts = 0

        def send():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise requests.Timeout("timed out")
            return FakeResponse(200)

        response = post_with_backoff(send, lambda: None, sleep=waits.append)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(attempts, 2)
        self.assertEqual(waits, [1])

    def test_value_error_propagates_immediately(self):
        waits = []
        attempts = 0

        def send():
            nonlocal attempts
            attempts += 1
            raise ValueError("bad input")

        with self.assertRaises(ValueError):
            post_with_backoff(send, lambda: None, sleep=waits.append)

        self.assertEqual(attempts, 1)
        self.assertEqual(waits, [])

    def test_429_http_date_10_seconds_ahead_then_success(self):
        fixed_now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)
        responses = [
            FakeResponse(429, headers={"Retry-After": "Sat, 28 Nov 2026 12:00:10 GMT"}),
            FakeResponse(200),
        ]
        waits = []
        attempts = 0

        def send():
            nonlocal attempts
            attempts += 1
            return responses.pop(0)

        response = post_with_backoff(
            send,
            lambda: None,
            sleep=waits.append,
            now=lambda: fixed_now,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(attempts, 2)
        self.assertEqual(waits, [10.0])

    def test_429_over_60_seconds_returns_original_without_retry(self):
        original = FakeResponse(429, headers={"Retry-After": "61"})
        waits = []
        attempts = 0

        def send():
            nonlocal attempts
            attempts += 1
            return original

        response = post_with_backoff(send, lambda: None, sleep=waits.append)
        self.assertIs(response, original)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(attempts, 1)
        self.assertEqual(waits, [])

    def test_cache_hit_skips_http_and_budget(self):
        configure_budget(0)
        wav_bytes = make_wav_bytes()

        with tempfile.TemporaryDirectory() as temp:
            old_cwd = Path.cwd()
            try:
                os.chdir(temp)
                request = {
                    "version": 1,
                    "endpoint": SPEAK_URL,
                    "model": "indic-speak",
                    "input": "नमस्ते",
                    "voice": VOICE,
                    "language": "hi",
                }
                digest = hashlib.sha256(
                    json.dumps(request, sort_keys=True).encode("utf-8")
                ).hexdigest()
                cache_file = Path(".cache/bodhan_eval/speech") / f"{digest}.wav"
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_bytes(wav_bytes)

                with patch("bodhan_eval.synthesis.requests.post") as post_mock:
                    result = synthesize_wav("नमस्ते", "hi")

                self.assertEqual(result, wav_bytes)
                post_mock.assert_not_called()
                self.assertEqual(budget_summary()["estimated_reserved_inr"], 0.0)
                self.assertEqual(budget_summary()["calls_skipped"], 0)
            finally:
                os.chdir(old_cwd)


class ClientRetryIntegrationTests(unittest.TestCase):
    def setUp(self):
        configure_budget(None)

    def test_synthesis_retries_once_through_entry_point(self):
        wav_bytes = make_wav_bytes()
        responses = [
            FakeResponse(429, headers={"Retry-After": "2"}),
            FakeResponse(200, content=wav_bytes),
        ]

        with tempfile.TemporaryDirectory() as temp:
            old_cwd = Path.cwd()
            try:
                os.chdir(temp)
                with (
                    patch.dict(os.environ, {"BODHAN_SPEAK_KEY": "test-key"}),
                    patch("bodhan_eval.synthesis.requests.post", side_effect=responses) as post_mock,
                    patch("bodhan_eval.retry.time.sleep") as sleep_mock,
                ):
                    result = synthesize_wav("नमस्ते", "hi")

                self.assertEqual(result, wav_bytes)
                self.assertEqual(post_mock.call_count, 2)
                sleep_mock.assert_called_once_with(2)
            finally:
                os.chdir(old_cwd)

    def test_transcription_retries_once_through_entry_point(self):
        wav_bytes = make_wav_bytes()
        responses = [
            FakeResponse(503),
            FakeResponse(200, payload={"text": "नमस्ते"}),
        ]

        with tempfile.TemporaryDirectory() as temp:
            old_cwd = Path.cwd()
            try:
                os.chdir(temp)
                audio_path = Path(temp) / "sample.wav"
                audio_path.write_bytes(wav_bytes)
                with (
                    patch.dict(os.environ, {"BODHAN_TRANSCRIBE_KEY": "test-key"}),
                    patch("bodhan_eval.transcription.requests.post", side_effect=responses) as post_mock,
                    patch("bodhan_eval.retry.time.sleep") as sleep_mock,
                ):
                    result = transcribe_wav(audio_path, "hi")

                self.assertEqual(result, "नमस्ते")
                self.assertEqual(post_mock.call_count, 2)
                sleep_mock.assert_called_once_with(1)
            finally:
                os.chdir(old_cwd)

    def test_judge_retries_once_through_entry_point(self):
        responses = [
            FakeResponse(429, headers={"Retry-After": "3"}),
            FakeResponse(
                200,
                payload={"choices": [{"message": {"content": '{"flags": []}'}}]},
            ),
        ]

        with tempfile.TemporaryDirectory() as temp:
            old_cwd = Path.cwd()
            try:
                os.chdir(temp)
                with (
                    patch.dict(
                        os.environ,
                        {
                            "LLM_BASE_URL": "https://example.invalid/v1",
                            "LLM_MODEL": "test-model",
                            "LLM_API_KEY": "test-key",
                        },
                    ),
                    patch("bodhan_eval.judge.requests.post", side_effect=responses) as post_mock,
                    patch("bodhan_eval.retry.time.sleep") as sleep_mock,
                ):
                    accepted, rejected = judge_translation(
                        "Hello", "नमस्ते", "hi", use_cache=True
                    )

                self.assertEqual((accepted, rejected), ([], 0))
                self.assertEqual(post_mock.call_count, 2)
                sleep_mock.assert_called_once_with(3)
                self.assertEqual(budget_summary()["unpriced_judge_calls"], 2)
            finally:
                os.chdir(old_cwd)
