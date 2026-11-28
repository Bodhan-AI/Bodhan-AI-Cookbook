import struct
import wave
from pathlib import Path


def wav_duration_seconds(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as audio:
            return round(audio.getnframes() / audio.getframerate(), 3)
    except (OSError, EOFError, wave.Error) as exc:
        raise ValueError("Audio could not be opened as a PCM WAV file.") from exc

def longest_silent_span(path: Path) -> tuple[float, float] | None:
    """Find the longest run of completely silent 20 ms windows."""
    try:
        with wave.open(str(path), "rb") as audio:
            if audio.getsampwidth() != 2:
                raise ValueError("Silence check requires a 16-bit PCM WAV.")

            rate = audio.getframerate()
            total_frames = audio.getnframes()
            if total_frames == 0:
                raise ValueError("WAV contains no audio frames.")

            frame_bytes = audio.getnchannels() * 2
            window_frames = max(1, rate // 50)
            silent_start = None
            longest = (0, 0)

            for start in range(0, total_frames, window_frames):
                count = min(window_frames, total_frames - start)
                chunk = audio.readframes(count)
                if len(chunk) != count * frame_bytes:
                    raise ValueError("WAV audio data is truncated.")

                if any(chunk):
                    silent_start = None
                    continue

                if silent_start is None:
                    silent_start = start

                end = start + count
                if end - silent_start > longest[1] - longest[0]:
                    longest = (silent_start, end)

            if longest == (0, 0):
                return None
            return longest[0] / rate, longest[1] / rate

    except (OSError, EOFError, wave.Error) as exc:
        raise ValueError("Audio could not be read as a PCM WAV file.") from exc

def strongest_clipping_window(path: Path) -> tuple[float, float, float] | None:
    """Return the start, end, and fraction of full-scale samples."""
    best = None

    try:
        with wave.open(str(path), "rb") as audio:
            if audio.getsampwidth() != 2:
                raise ValueError("Clipping check requires a 16-bit PCM WAV.")

            rate = audio.getframerate()
            channels = audio.getnchannels()
            total_frames = audio.getnframes()
            if total_frames == 0:
                raise ValueError("WAV contains no audio frames.")

            window_frames = max(1, rate // 10)  # About 100 ms

            for start in range(0, total_frames, window_frames):
                count = min(window_frames, total_frames - start)
                raw = audio.readframes(count)
                if len(raw) != count * channels * 2:
                    raise ValueError("WAV audio data is truncated.")

                full_scale = sum(
                    sample in (-32768, 32767)
                    for (sample,) in struct.iter_unpack("<h", raw)
                )
                fraction = full_scale / (count * channels)

                if fraction > 0 and (best is None or fraction > best[2]):
                    best = (start / rate, (start + count) / rate, fraction)

    except (OSError, EOFError, wave.Error) as exc:
        raise ValueError("Audio could not be read as a PCM WAV file.") from exc

    return best