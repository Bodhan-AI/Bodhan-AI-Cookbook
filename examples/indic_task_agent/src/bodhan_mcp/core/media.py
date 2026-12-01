"""Audio plumbing with ffmpeg: probing, decoding, silence-aware windows and WAV/MP3 assembly.

Audio is decoded once to 16 kHz mono PCM. ffmpeg's `silencedetect` (with a
threshold derived from the recording's own loudness) finds pauses; windows for
Indic-Transcribe are cut inside pauses, never mid-word, and long silences are
trimmed before upload so they are neither billed nor hallucinated over.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import re
import shutil
import sys
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

from ..errors import ErrorCode, ToolFailure

log = logging.getLogger(__name__)

ASR_SAMPLE_RATE = 16000


@dataclass
class MediaInfo:
    duration: float | None
    container: str | None
    has_audio: bool
    has_video: bool
    audio_codec: str | None = None
    sample_rate: int | None = None
    channels: int | None = None
    video_codec: str | None = None
    width: int | None = None
    height: int | None = None


@dataclass(frozen=True)
class Window:
    start: float
    end: float
    silent: bool = False
    cut: str = "silence"  # how the end was chosen: "silence", "hard" (no pause found) or "end"

    @property
    def length(self) -> float:
        return max(0.0, self.end - self.start)


def find_ffmpeg(override: str | None = None) -> str:
    if override:
        if Path(override).exists() or shutil.which(override):
            return override
        raise ToolFailure(ErrorCode.INTERNAL_ERROR, f"BODHAN_FFMPEG points to '{override}', which does not exist.")
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - depends on the environment
        raise ToolFailure(
            ErrorCode.INTERNAL_ERROR,
            "ffmpeg is not available, so audio and video cannot be decoded.",
            hint="Install ffmpeg (apt install ffmpeg / brew install ffmpeg) or set BODHAN_FFMPEG to its path.",
        ) from exc


async def run_ffmpeg(
    ffmpeg: str, args: list[str], stdin: bytes | None = None, timeout: float = 900.0
) -> tuple[int, bytes, str]:
    base = [ffmpeg, "-hide_banner"]
    if stdin is None:
        base.append("-nostdin")
    proc = await asyncio.create_subprocess_exec(
        *base,
        *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise ToolFailure(ErrorCode.MEDIA_DECODE_FAILED, f"ffmpeg did not finish within {timeout:.0f} s.") from exc
    return proc.returncode or 0, out, err.decode("utf-8", "replace")


_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_INPUT = re.compile(r"Input #0, ([^,]+(?:,[^,]+)*?), from")
_STREAM = re.compile(r"Stream #\d+:\d+[^:]*: (Audio|Video): ([^\s,]+)(.*)")


def _last_error_line(stderr: str) -> str:
    lines = [line.strip() for line in stderr.strip().splitlines() if line.strip()]
    return lines[-1][:200] if lines else "unknown error"


async def probe(ffmpeg: str, path: Path) -> MediaInfo:
    _, _, err = await run_ffmpeg(ffmpeg, ["-i", str(path)], timeout=60)
    streams = _STREAM.findall(err)
    if not streams:
        raise ToolFailure(
            ErrorCode.MEDIA_DECODE_FAILED,
            f"Could not read any audio or video stream from {path.name}: {_last_error_line(err)}",
            hint="The file may be corrupt or in an unusual format; re-encode it to WAV, MP3 or MP4.",
        )
    duration = None
    if m := _DURATION.search(err):
        duration = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    container = (m[1].split(",")[0].strip() if (m := _INPUT.search(err)) else None) or None
    info = MediaInfo(duration=duration, container=container, has_audio=False, has_video=False)
    for kind, codec, rest in streams:
        if kind == "Audio" and not info.has_audio:
            info.has_audio = True
            info.audio_codec = codec
            if sr := re.search(r"(\d+) Hz", rest):
                info.sample_rate = int(sr[1])
            if "mono" in rest:
                info.channels = 1
            elif "stereo" in rest:
                info.channels = 2
            elif ch := re.search(r"(\d+) channels", rest):
                info.channels = int(ch[1])
        elif kind == "Video" and "attached pic" not in rest and not info.has_video:
            info.has_video = True
            info.video_codec = codec
            if size := re.search(r"\b(\d{2,5})x(\d{2,5})\b", rest):
                info.width, info.height = int(size[1]), int(size[2])
    return info


async def decode_audio(
    ffmpeg: str, path: Path, sample_rate: int = ASR_SAMPLE_RATE, max_seconds: float | None = None
) -> tuple[bytes, float | None]:
    """Decode the first audio stream to 16-bit mono PCM. Returns (pcm, mean_volume_db)."""
    args = ["-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(sample_rate)]
    if max_seconds:
        args += ["-t", f"{max_seconds:.3f}"]
    args += ["-af", "volumedetect", "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"]
    code, out, err = await run_ffmpeg(ffmpeg, args)
    if code != 0 or not out:
        if "matches no streams" in err or "does not contain any stream" in err:
            raise ToolFailure(ErrorCode.UNSUPPORTED_FORMAT, f"{path.name} has no audio track.")
        raise ToolFailure(
            ErrorCode.MEDIA_DECODE_FAILED,
            f"Could not decode the audio in {path.name}: {_last_error_line(err)}",
            hint="Re-encode the file to WAV or MP3 and try again.",
        )
    mean = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB", err)
    return out, float(mean[1]) if mean else None


_SIL_START = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SIL_END = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")


async def detect_silences(
    ffmpeg: str, pcm: bytes, sample_rate: int, noise_db: float, min_silence: float = 0.3
) -> list[tuple[float, float]]:
    args = [
        "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
        "-af", f"silencedetect=noise={noise_db:.1f}dB:d={min_silence}", "-f", "null", "-",
    ]  # fmt: skip
    code, _, err = await run_ffmpeg(ffmpeg, args, stdin=pcm)
    if code != 0:
        log.warning("silencedetect failed: %s", _last_error_line(err))
        return []
    duration = len(pcm) / (2 * sample_rate)
    silences: list[tuple[float, float]] = []
    start: float | None = None
    for line in err.splitlines():
        if m := _SIL_START.search(line):
            start = max(0.0, float(m[1]))
        elif (m := _SIL_END.search(line)) and start is not None:
            silences.append((start, min(duration, float(m[1]))))
            start = None
    if start is not None:
        silences.append((start, duration))
    return silences


def silence_threshold(mean_volume_db: float | None) -> float:
    """A pause is anything ~14 dB quieter than the recording's average loudness."""
    if mean_volume_db is None or math.isinf(mean_volume_db):
        return -35.0
    return max(-60.0, min(-25.0, mean_volume_db - 14.0))


def plan_windows(
    duration: float,
    silences: list[tuple[float, float]],
    max_len: float,
    target_len: float | None = None,
    min_len: float = 1.0,
    trim: bool = True,
) -> list[Window]:
    """Cut [0, duration] into windows of at most `max_len`, preferring cuts inside pauses near `target_len`."""
    target = min(target_len or max_len, max_len)
    silences = sorted(silences)
    raw: list[Window] = []
    start = 0.0
    while duration - start > 0.05:
        if duration - start <= max_len:
            raw.append(Window(start, duration, cut="end"))
            break
        lo = start + max(min_len, 0.5 * target)
        hi = start + max_len
        if duration - hi < min_len:  # never leave a sliver of speech for a last window
            hi = duration - min_len
        best: tuple[float, float] | None = None
        for s0, s1 in silences:
            a, b = max(s0, lo), min(s1, hi)
            if a > b:
                continue
            point = min(max(start + target, a), b)
            if b - a >= 0.3:  # stay a little inside a long pause
                point = min(max(point, a + 0.1), b - 0.1)
            score = abs(point - (start + target)) - 2.0 * min(s1 - s0, 1.0)
            if best is None or score < best[0]:
                best = (score, point)
        end, cut = (best[1], "silence") if best else (hi, "hard")
        raw.append(Window(start, end, cut=cut))
        start = end
    if not trim:
        return raw
    return [_trim(w, silences) for w in raw]


def _trim(w: Window, silences: list[tuple[float, float]], keep: float = 0.25) -> Window:
    covered = 0.0
    start, end = w.start, w.end
    for s0, s1 in silences:
        overlap = min(s1, w.end) - max(s0, w.start)
        if overlap > 0:
            covered += overlap
        if s0 <= start + 0.01 and s1 > start and s1 - start > 2 * keep:
            start = min(s1 - keep, end)
        if s1 >= end - 0.01 and s0 < end and end - s0 > 2 * keep:
            end = max(s0 + keep, start)
    coverage = covered / w.length if w.length > 0 else 1.0
    silent = coverage >= 0.97 or (end - start < 0.3 and coverage >= 0.5)
    return Window(round(start, 3), round(end, 3), silent=silent, cut=w.cut)


def slice_pcm(pcm: bytes, sample_rate: int, start: float, end: float) -> bytes:
    a = max(0, round(start * sample_rate)) * 2
    b = min(len(pcm) // 2, round(end * sample_rate)) * 2
    return pcm[a:b]


def pcm_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


def read_wav(data: bytes) -> tuple[bytes, int]:
    """Return (16-bit mono PCM, sample_rate) from WAV bytes; raises ValueError if not plain PCM16."""
    with wave.open(io.BytesIO(data), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("not 16-bit PCM")
        frames = w.readframes(w.getnframes())
        channels, rate = w.getnchannels(), w.getframerate()
    if channels == 2:
        samples = _samples(frames)
        mono = array("h", ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples) - 1, 2)))
        frames = _to_bytes(mono)
    elif channels != 1:
        raise ValueError(f"{channels} channels")
    return frames, rate


async def wav_to_pcm(ffmpeg: str, data: bytes, sample_rate: int) -> bytes:
    """Decode arbitrary audio bytes to mono PCM16 at `sample_rate` (used when `read_wav` cannot)."""
    args = ["-i", "pipe:0", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"]
    code, out, err = await run_ffmpeg(ffmpeg, args, stdin=data)
    if code != 0 or not out:
        raise ToolFailure(ErrorCode.UPSTREAM_BAD_RESPONSE, f"Could not decode generated audio: {_last_error_line(err)}")
    return out


async def resample_pcm(ffmpeg: str, pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    if src_rate == dst_rate:
        return pcm
    args = [
        "-f",
        "s16le",
        "-ar",
        str(src_rate),
        "-ac",
        "1",
        "-i",
        "pipe:0",
        "-ar",
        str(dst_rate),
        "-f",
        "s16le",
        "pipe:1",
    ]
    code, out, err = await run_ffmpeg(ffmpeg, args, stdin=pcm)
    if code != 0:
        raise ToolFailure(ErrorCode.INTERNAL_ERROR, f"Resampling failed: {_last_error_line(err)}")
    return out


def _samples(pcm: bytes) -> array:
    a = array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    return a


def _to_bytes(a: array) -> bytes:
    if sys.byteorder == "big":
        a = array("h", a)
        a.byteswap()
    return a.tobytes()


def rms_dbfs(pcm: bytes) -> float:
    samples = _samples(pcm)
    if not samples:
        return -120.0
    step = max(1, len(samples) // 200_000)
    picked = samples[::step]
    rms = math.sqrt(sum(x * x for x in picked) / len(picked))
    return 20 * math.log10(rms / 32768) if rms > 0 else -120.0


def silence_pcm(sample_rate: int, ms: int) -> bytes:
    return b"\x00\x00" * int(sample_rate * ms / 1000)


def pcm_seconds(pcm: bytes, sample_rate: int) -> float:
    return len(pcm) / (2 * sample_rate)


AI_LABEL = "AI-generated speech (Bodhan Indic-Speak, fixed voice library; not a recording of a real person)"


async def write_audio(
    ffmpeg: str, pcm: bytes, sample_rate: int, out_path: Path, fmt: str, tags: dict[str, str]
) -> None:
    """Encode PCM to MP3 or WAV with metadata tags (including the AI-generated label)."""
    args = ["-y", "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0"]
    for key, value in tags.items():
        args += ["-metadata", f"{key}={value}"]
    if fmt == "mp3":
        args += ["-codec:a", "libmp3lame", "-q:a", "4", "-id3v2_version", "3"]
    else:
        args += ["-codec:a", "pcm_s16le"]
    args.append(str(out_path))
    code, _, err = await run_ffmpeg(ffmpeg, args, stdin=pcm)
    if code != 0:
        raise ToolFailure(ErrorCode.INTERNAL_ERROR, f"Could not write {out_path.name}: {_last_error_line(err)}")
