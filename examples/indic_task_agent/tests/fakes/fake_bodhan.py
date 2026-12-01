"""A fake Bodhan API: the real endpoints and response shapes, deterministic behaviour, no network, no cost.

- Speech synthesis returns a quiet tone whose length is unique per request and remembers the text it "spoke";
  transcription maps an audio length back to that text, so back-transcription checks really pass.
- Other audio is "transcribed" into words of a language chosen by the tone's pitch (see TONE_LANGUAGE),
  so tests can build multilingual clip sets from synthetic tones.
- Translation maps letters into the target script (digits and punctuation kept), so script and number checks work.
- Fault injection: 429 bursts, a 404 /translate route, truncation, TTS omissions and ASR repetition loops.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import itertools
import json
import math
import struct
import time
import unicodedata
import wave
from collections import Counter
from dataclasses import dataclass, field

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

TONE_LANGUAGE = {220: "hi", 330: "te", 440: "ta", 550: "en", 660: "bn", 770: "mr"}

WORDS = {
    "hi": "आज हम एक नई कहानी सुनेंगे जिसमें गाँव के लोग मिलकर पानी बचाने का काम करते हैं और सबको फायदा होता है",
    "te": "ఈ రోజు మనం ఒక కొత్త కథ విందాం గ్రామ ప్రజలు కలిసి నీటిని కాపాడుతారు అందరికీ మేలు జరుగుతుంది",
    "ta": "இன்று நாம் ஒரு புதிய கதை கேட்போம் கிராம மக்கள் சேர்ந்து தண்ணீரை சேமிக்கிறார்கள் அனைவருக்கும் நன்மை",
    "en": "today we will hear a new story where the village people work together to save water for everyone",
    "bn": "আজ আমরা একটি নতুন গল্প শুনব যেখানে গ্রামের মানুষ একসাথে জল বাঁচানোর কাজ করে সবার উপকার হয়",
    "mr": "आज आपण एक नवीन गोष्ट ऐकणार आहोत ज्यात गावातील लोक मिळून पाणी वाचवण्याचे काम करतात आणि सर्वांना फायदा होतो",
}
SCRIPT_RANGES = {
    "Devanagari": (0x0915, 0x0939),
    "Bengali": (0x0995, 0x09B9),
    "Tamil": (0x0B95, 0x0BB9),
    "Telugu": (0x0C15, 0x0C39),
    "Kannada": (0x0C95, 0x0CB9),
    "Malayalam": (0x0D15, 0x0D39),
    "Gujarati": (0x0A95, 0x0AB9),
    "Gurmukhi": (0x0A15, 0x0A39),
    "Oriya": (0x0B15, 0x0B39),
    "Arabic": (0x0628, 0x064A),
    "OlChiki": (0x1C5A, 0x1C77),
    "MeeteiMayek": (0xABC0, 0xABDA),
}
TARGET_SCRIPT = {
    "hi": "Devanagari", "mr": "Devanagari", "ne": "Devanagari", "mai": "Devanagari", "kok": "Devanagari",
    "sa": "Devanagari", "doi": "Devanagari", "brx": "Devanagari", "sd": "Devanagari", "ks-Deva": "Devanagari",
    "bn": "Bengali", "as": "Bengali", "mni-Beng": "Bengali", "ta": "Tamil", "te": "Telugu", "kn": "Kannada",
    "ml": "Malayalam", "gu": "Gujarati", "pa": "Gurmukhi", "or": "Oriya", "ur": "Arabic", "ks": "Arabic",
    "sd-Arab": "Arabic", "sat": "OlChiki", "mni": "MeeteiMayek",
}  # fmt: skip
DEFAULT_OCR = (
    "# अभ्यास पत्रक\n\nनीचे दी गई तालिका भरें।\n\n| नाम | अंक |\n|---|---|\n| राम | 10 |\n| सीता | 9 |\n\n"
    "प्रश्न 1: अपना नाम लिखें।"
)


def _letters(script: str) -> list[str]:
    start, end = SCRIPT_RANGES[script]
    return [chr(cp) for cp in range(start, end + 1) if unicodedata.category(chr(cp)) == "Lo"]


def fake_translate(text: str, target: str) -> str:
    if target == "en":
        return "".join(
            (chr(ord("a") + ord(ch) % 26) if (ch.isalpha() and not ch.isascii()) else ch)
            for ch in text
            if unicodedata.category(ch) not in ("Mn", "Mc")
        )
    pool = _letters(TARGET_SCRIPT.get(target, "Devanagari"))
    return "".join(pool[ord(ch) % len(pool)] if ch.isalpha() else ch for ch in text)


def tone_wav(seconds: float, rate: int = 24000, freq: float = 220.0, amplitude: int = 3000) -> bytes:
    n = round(seconds * rate)
    frames = struct.pack(f"<{n}h", *(int(amplitude * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(frames)
    return buf.getvalue()


def _wav_info(data: bytes) -> tuple[float, float]:
    """(duration seconds, dominant frequency estimated from zero crossings)."""
    with wave.open(io.BytesIO(data)) as w:
        rate, frames = w.getframerate(), w.readframes(w.getnframes())
    samples = struct.unpack(f"<{len(frames) // 2}h", frames)
    duration = len(samples) / rate
    crossings = sum(1 for a, b in itertools.pairwise(samples) if (a < 0) != (b < 0))
    return duration, crossings / 2 / duration if duration else 0.0


@dataclass
class FakeBodhan:
    tts_omit_over: int | None = None  # TTS "forgets" the second half of texts longer than this
    tts_reject_over: int | None = None  # TTS answers 422 for texts longer than this
    asr_loop_once: bool = False  # the first long window transcribed comes back as a repetition loop
    translate_route_missing: bool = False  # POST /translate answers 404 (as the live gateway did in Oct 2026)
    truncate_marker: str = "TRUNCATE_ME"  # translation of a text containing this is truncated unless short
    ocr_markdown: str = DEFAULT_OCR
    fail_next: Counter = field(default_factory=Counter)  # endpoint -> number of 429s to return first
    retry_after: float = 0.0  # and each of them refuses every request for this long, as the live gateway does
    refused: Counter = field(default_factory=Counter)  # endpoint -> 429s answered
    latency: float = 0.0  # seconds before each answer, so parallel requests overlap as they do over a network
    rejected_keys: set[str] = field(default_factory=set)
    spoken: dict[int, str] = field(default_factory=dict)  # duration in 10 ms units -> text
    calls: list[tuple[str, str]] = field(default_factory=list)  # (endpoint, sha256 of the request body)

    def __post_init__(self) -> None:
        self._closed_until: dict[str, float] = {}  # endpoint -> when a 429's window reopens
        self.app = Starlette(
            routes=[
                Route("/v1/audio/transcriptions", self.transcribe, methods=["POST"]),
                Route("/translate", self.translate, methods=["POST"]),
                Route("/v1/chat/completions", self.chat, methods=["POST"]),
                Route("/v1/audio/speech", self.speak, methods=["POST"]),
            ]
        )

    # -- helpers ---------------------------------------------------------------

    def count(self, endpoint: str) -> int:
        return sum(1 for e, _ in self.calls if e == endpoint)

    def duplicate_sends(self) -> int:
        return sum(n - 1 for n in Counter(self.calls).values() if n > 1)

    async def _gate(self, request: Request, endpoint: str) -> Response | None:
        body = await request.body()
        self.calls.append((endpoint, hashlib.sha256(body).hexdigest()))
        await asyncio.sleep(self.latency)
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or not auth[7:].strip():
            return JSONResponse({"error": {"message": "missing key", "code": "unauthorized"}}, status_code=401)
        if auth[7:] in self.rejected_keys:
            return JSONResponse({"error": {"message": "invalid key", "code": "key_invalid"}}, status_code=401)
        now = time.monotonic()
        forced = self.fail_next[endpoint] > 0
        if forced:
            self.fail_next[endpoint] -= 1
            self._closed_until[endpoint] = now + self.retry_after
        if forced or now < self._closed_until.get(endpoint, 0.0):
            self.refused[endpoint] += 1
            wait = max(0.0, self._closed_until[endpoint] - now)
            return JSONResponse(
                {"error": {"message": "slow down", "code": "rate_limited", "request_id": "req-429"}},
                status_code=429,
                headers={"retry-after": f"{wait:g}"},
            )
        return None

    # -- endpoints -------------------------------------------------------------

    async def transcribe(self, request: Request) -> Response:
        if (denied := await self._gate(request, "transcribe")) is not None:
            return denied
        form = await request.form()
        data = await form["file"].read()  # type: ignore[union-attr]
        language = form.get("language")
        duration, freq = _wav_info(data)
        key = round(duration * 100)
        for delta in (0, -1, 1, -2, 2):
            if key + delta in self.spoken:
                return JSONResponse({"text": self.spoken[key + delta]})
        nearest = min(TONE_LANGUAGE, key=lambda f: abs(f - freq))
        lang = str(language) if language else TONE_LANGUAGE[nearest]
        pool = WORDS.get(lang, WORDS["hi"]).split()
        n = max(1, round(duration * 2.2))
        start = key % len(pool)
        text = " ".join(pool[(start + i) % len(pool)] for i in range(n))
        if self.asr_loop_once and duration > 8:
            self.asr_loop_once = False
            text = " ".join([pool[0]] * 40)
        return JSONResponse({"text": text}, headers={"x-request-id": f"req-asr-{key}"})

    def _translation(self, text: str, target: str) -> tuple[str, bool]:
        out = fake_translate(text, target)
        if self.truncate_marker in text and len(text) > 60:
            return out[: len(out) // 2], True
        return out, False

    async def translate(self, request: Request) -> Response:
        if self.translate_route_missing:
            self.calls.append(("translate-404", hashlib.sha256(await request.body()).hexdigest()))
            await asyncio.sleep(self.latency)
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        if (denied := await self._gate(request, "translate")) is not None:
            return denied
        body = await request.json()
        out, truncated = self._translation(body["text"], body["target_language"])
        return JSONResponse(
            {
                "translation": out,
                "target_language": body["target_language"],
                "script": body.get("script", "native"),
                "truncated": truncated,
                "usage": {"output_tokens": max(1, len(out) // 2)},
            }
        )

    async def chat(self, request: Request) -> Response:
        body = json.loads(await request.body())
        if body.get("model") == "indic-translate":
            if (denied := await self._gate(request, "translate")) is not None:
                return denied
            text = body["messages"][-1]["content"]
            target = body.get("target_language") or body.get("target_language_code")
            out, truncated = self._translation(text, target)
            return JSONResponse(
                {
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": out},
                            "finish_reason": "length" if truncated else "stop",
                        }
                    ],
                    "usage": {"completion_tokens": max(1, len(out) // 2)},
                }
            )
        if (denied := await self._gate(request, "ocr")) is not None:
            return denied
        n = self.count("ocr")
        markdown = self.ocr_markdown.replace("{n}", str(n))
        blocks = [
            {
                "order": 0,
                "label": "text",
                "type": "text",
                "bbox_xyxy": [10, 10, 300, 40],
                "conf": 0.98,
                "text": markdown[:40],
            }
        ]
        return JSONResponse(
            {
                "choices": [{"message": {"role": "assistant", "content": markdown}, "finish_reason": "stop"}],
                "blocks": blocks,
            }
        )

    async def speak(self, request: Request) -> Response:
        if (denied := await self._gate(request, "speak")) is not None:
            return denied
        body = await request.json()
        text = body["input"]
        instructions = json.loads(body.get("instructions") or "{}")
        if not body.get("voice") or not instructions.get("lang"):
            return JSONResponse({"error": {"message": "voice and lang are required"}}, status_code=422)
        if self.tts_reject_over and len(text) > self.tts_reject_over:
            return JSONResponse({"error": {"message": "input too long for this voice"}}, status_code=422)
        heard = text
        if self.tts_omit_over and len(text) > self.tts_omit_over:
            heard = text[: len(text) // 2]
        key = round(0.4 * 100 + len(text) / 14 * 100)
        while key in self.spoken:
            key += 1
        self.spoken[key] = heard
        return Response(tone_wav(key / 100), media_type="audio/wav", headers={"x-request-id": f"req-tts-{key}"})


def speech_like_wav(path, parts: list[tuple[float, int]], pause: float = 0.7, rate: int = 16000) -> float:
    """Write a WAV of tone 'utterances' (seconds, Hz) separated by silent pauses. Returns its duration."""
    samples: list[int] = []
    for seconds, freq in parts:
        n = int(seconds * rate)
        samples.extend(int(4000 * math.sin(2 * math.pi * freq * i / rate)) for i in range(n))
        samples.extend([0] * int(pause * rate))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return len(samples) / rate
