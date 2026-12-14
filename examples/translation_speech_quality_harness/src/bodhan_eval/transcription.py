from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import wave
import requests
from .budget import require_live_call
from .retry import post_with_backoff


TRANSCRIBE_URL = "https://api.bodhan.ai/v1/audio/transcriptions"


def estimate_transcription_cost(audio_bytes: bytes) -> Decimal:
    try:
        with wave.open(io.BytesIO(audio_bytes), "rb") as audio:
            frames = audio.getnframes()
            rate = audio.getframerate()
    except (EOFError, wave.Error) as exc:
        raise ValueError("Could not measure the WAV for transcription.") from exc

    reserved_seconds = (frames + rate - 1) // rate
    return Decimal(reserved_seconds) * Decimal("0.10") / Decimal("60")


def _request_transcript(audio_bytes: bytes, language: str) -> str:
    estimate = estimate_transcription_cost(audio_bytes)
    key = os.environ.get("BODHAN_TRANSCRIBE_KEY", "").strip()
    if not key:
        raise ValueError("BODHAN_TRANSCRIBE_KEY is missing.")

    try:
        response = post_with_backoff(
            lambda: requests.post(
                TRANSCRIBE_URL,
                headers={"Authorization": f"Bearer {key}"},
                files={"file": ("audio.wav", audio_bytes, "audio/wav")},
                data={"model": "indic-transcribe", "language": language},
                timeout=60,
            ),
            lambda: require_live_call("Indic-Transcribe", estimate),
        )
    except requests.RequestException as exc:
        raise ValueError(
            f"Transcription request failed: {type(exc).__name__}."
        ) from exc

    if not response.ok:
        raise ValueError(f"Indic-Transcribe returned HTTP {response.status_code}.")

    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError("Indic-Transcribe returned invalid JSON.") from exc

    transcript = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(transcript, str) or not transcript.strip():
        raise ValueError("Indic-Transcribe returned no usable transcript.")

    return transcript.strip()


def transcribe_wav(path: Path, language: str) -> str:
    try:
        audio_bytes = path.read_bytes()
    except OSError as exc:
        raise ValueError("Could not read the WAV for transcription.") from exc

    request = {
        "version": 1,
        "endpoint": TRANSCRIBE_URL,
        "model": "indic-transcribe",
        "language": language,
        "audio_sha256": hashlib.sha256(audio_bytes).hexdigest(),
    }
    cache_key = hashlib.sha256(
        json.dumps(request, sort_keys=True).encode("utf-8")
    ).hexdigest()
    cache_dir = Path(".cache") / "bodhan_eval" / "transcriptions"
    cache_file = cache_dir / f"{cache_key}.json"

    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cached = None

    if isinstance(cached, str) and cached.strip():
        return cached

    transcript = _request_transcript(audio_bytes, language)

    temporary_path = None
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=cache_dir, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(transcript, temporary, ensure_ascii=False)
        temporary_path.replace(cache_file)
    except OSError as exc:
        raise ValueError("Could not save the transcription cache.") from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return transcript