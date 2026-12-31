"""Unit tests that need no API keys or ffmpeg."""

from __future__ import annotations

from bodhan_mcp.client import cache_key, price_ocr, price_speak, price_transcribe, price_translate, sha256_bytes
from bodhan_mcp.media_utils import detect_script, pack_segments, split_text_chunks


def test_pricing_formulae():
    assert abs(price_transcribe(60) - 0.10) < 1e-9
    assert abs(price_transcribe(30) - 0.05) < 1e-9  # 30 s ceil -> 30/60 * 0.10
    assert abs(price_translate(10_000) - 0.20) < 1e-9
    assert abs(price_speak(10_000) - 6.0) < 1e-9
    assert abs(price_ocr(3) - 0.60) < 1e-9


def test_cache_key_stable():
    a = cache_key("indic-transcribe", sha256_bytes(b"abc"), {"language": "hi"})
    b = cache_key("indic-transcribe", sha256_bytes(b"abc"), {"language": "hi"})
    c = cache_key("indic-transcribe", sha256_bytes(b"abc"), {"language": "ta"})
    assert a == b
    assert a != c


def test_split_text_translate_limit():
    text = " ".join(["यह एक वाक्य है।"] * 200)
    chunks = split_text_chunks(text, purpose="translate")
    assert chunks
    assert all(len(c) <= 1500 for c in chunks)
    assert "".join(chunks).replace(" ", "")  # nothing dropped wholesale


def test_split_text_speak_limit():
    text = "Hello world. " * 80
    chunks = split_text_chunks(text, purpose="speak")
    assert chunks
    assert all(len(c) <= 400 for c in chunks)


def test_pack_segments_short():
    assert pack_segments("Hi.", 400) == ["Hi."]


def test_detect_script_devanagari():
    profile = detect_script("नमस्ते दुनिया")
    assert profile["primary"] == "Devanagari"
    assert profile["letters"] > 0


def test_detect_script_tamil():
    profile = detect_script("வணக்கம்")
    assert profile["primary"] == "Tamil"