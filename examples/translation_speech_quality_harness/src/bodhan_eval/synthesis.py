from decimal import Decimal
import json
import os
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
import requests
from .budget import require_live_call
from .retry import post_with_backoff


SPEAK_URL = "https://api.bodhan.ai/v1/audio/speech"
VOICE = "Kavya"

def _request_wav(text: str, language: str) -> bytes:
    estimated_inr = Decimal(len(text)) * Decimal("6") / Decimal("10000")
    key = os.environ.get("BODHAN_SPEAK_KEY", "").strip()
    if not key:
        raise ValueError("BODHAN_SPEAK_KEY is missing.")

    try:
        response = post_with_backoff(
            lambda: requests.post(
                SPEAK_URL,
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": "indic-speak",
                    "input": text,
                    "voice": VOICE,
                    "instructions": json.dumps({"lang": language}),
                },
                timeout=60,
            ),
            lambda: require_live_call("Indic-Speak", estimated_inr),
        )
    except requests.RequestException as exc:
        raise ValueError(
            f"Speech generation request failed: {type(exc).__name__}."
        ) from exc

    if not response.ok:
        raise ValueError(f"Indic-Speak returned HTTP {response.status_code}.")

    audio = response.content
    if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise ValueError("Indic-Speak did not return a WAV file.")

    return audio

def synthesize_wav(text: str, language: str) -> bytes:
    request = {
        "version": 1,
        "endpoint": SPEAK_URL,
        "model": "indic-speak",
        "input": text,
        "voice": VOICE,
        "language": language,
    }
    cache_key = hashlib.sha256(
        json.dumps(request, sort_keys=True).encode("utf-8")
    ).hexdigest()
    cache_dir = Path(".cache") / "bodhan_eval" / "speech"
    cache_file = cache_dir / f"{cache_key}.wav"

    try:
        cached = cache_file.read_bytes()
    except FileNotFoundError:
        pass
    else:
        if cached[:4] == b"RIFF" and cached[8:12] == b"WAVE":
            return cached

    audio = _request_wav(text, language)
    cache_dir.mkdir(parents=True, exist_ok=True)

    temporary_path = None
    try:
        with NamedTemporaryFile(dir=cache_dir, delete=False) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(audio)
        temporary_path.replace(cache_file)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return audio