"""Shared fixtures. No test touches the network: Bodhan is replaced by FakeClient / a fake session."""
from __future__ import annotations

import io
import sys
import wave
from pathlib import Path

import pytest

RECIPE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RECIPE))


def tiny_wav(seconds: float = 0.2, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x01\x00" * int(rate * seconds))
    return buf.getvalue()


class FakeClient:
    """Stands in for BodhanClient. Translations/transliterations come from small tables."""

    def __init__(self, translations=None, transliterations=None, heard=None, ocr_result=None):
        self.translations = translations or {}
        self.transliterations = transliterations or {}
        self.heard = list(heard or [])
        self.ocr_result = ocr_result
        self.calls: list[tuple] = []

    def ephemeral(self):
        return self

    def translate(self, text, target_language):
        self.calls.append(("translate", text, target_language))
        return self.translations.get((text, target_language), text)

    def transliterate(self, text, language, script="roman"):
        self.calls.append(("transliterate", text, language, script))
        return self.transliterations.get((text, script), text)

    def speak(self, text, voice, lang, style=None):
        self.calls.append(("speak", text, voice, lang))
        return tiny_wav()

    def transcribe(self, wav, language=None, filename="answer.wav"):
        self.calls.append(("transcribe", language))
        return self.heard.pop(0) if self.heard else ""

    def ocr(self, png, table_format="html"):
        self.calls.append(("ocr",))
        return self.ocr_result


@pytest.fixture
def fake():
    return FakeClient


@pytest.fixture
def wav():
    return tiny_wav
