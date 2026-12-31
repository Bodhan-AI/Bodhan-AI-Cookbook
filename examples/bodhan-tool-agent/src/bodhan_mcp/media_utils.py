"""Local media helpers. No ASR / translation / TTS / OCR happens here — Bodhan only.

Uses ffprobe/ffmpeg, pymupdf (fitz), PIL and light Unicode script detection.
PDF text layers are never trusted: pages are rendered to PNG for indic-ocr.
"""

from __future__ import annotations

import difflib
import json
import re
import shutil
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .client import BodhanError

# Bodhan ASR/TTS stay reliable under ~30 s; we cut at 28 s for headroom.
SAFE_AUDIO_CHUNK_S = 28.0
MAX_AUDIO_CHUNK_S = 30.0

TRANSLATE_MAX_CHARS = 1500
SPEAK_MAX_CHARS = 400

AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".webm", ".amr", ".wma", ".aiff", ".aif"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".3gp", ".flv", ".wmv", ".mpeg", ".mpg"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
PDF_EXT = {".pdf"}

# Sentence terminators across Indic scripts.
_SENT_END = re.compile(r"(?<=[.?!।॥۔᱾])\s+|\n+")
_SOFT_BREAK = re.compile(r"(?<=[,;:،])\s+")

SCRIPT_RANGES: list[tuple[int, int, str]] = [
    (0x0900, 0x097F, "Devanagari"),
    (0x0980, 0x09FF, "Bengali"),
    (0x0A00, 0x0A7F, "Gurmukhi"),
    (0x0A80, 0x0AFF, "Gujarati"),
    (0x0B00, 0x0B7F, "Odia"),
    (0x0B80, 0x0BFF, "Tamil"),
    (0x0C00, 0x0C7F, "Telugu"),
    (0x0C80, 0x0CFF, "Kannada"),
    (0x0D00, 0x0D7F, "Malayalam"),
    (0x1C50, 0x1C7F, "OlChiki"),
    (0xABC0, 0xABFF, "MeeteiMayek"),
    (0xAAE0, 0xAAFF, "MeeteiMayek"),
    (0x0600, 0x06FF, "Arabic"),
    (0x0750, 0x077F, "Arabic"),
    (0xFB50, 0xFDFF, "Arabic"),
    (0xFE70, 0xFEFF, "Arabic"),
]


def ffmpeg_bin() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - environment specific
        raise BodhanError(
            "media_error",
            "ffmpeg is not available on PATH.",
            hint="Install ffmpeg (apt/winget/brew) or pip install imageio-ffmpeg.",
        ) from exc


def ffprobe_bin() -> str | None:
    return shutil.which("ffprobe")


def _run(args: list[str], *, timeout: float = 300, input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, input=input_bytes, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise BodhanError(
            "media_error", f"Command timed out after {timeout:.0f}s: {args[0]}", hint="File may be corrupt."
        ) from exc
    except FileNotFoundError as exc:
        raise BodhanError("media_error", f"Executable not found: {args[0]}", hint="Install ffmpeg/ffprobe.") from exc


def _script_of(ch: str) -> str | None:
    if "A" <= ch <= "Z" or "a" <= ch <= "z":
        return "Latin"
    code = ord(ch)
    for lo, hi, name in SCRIPT_RANGES:
        if lo <= code <= hi:
            return name
    return None


def detect_script(text: str) -> dict[str, Any]:
    """Character-script profile from Unicode ranges (not a language model)."""
    counts: dict[str, int] = {}
    letters = 0
    for ch in text:
        cat = unicodedata.category(ch)
        if cat[0] not in ("L", "M"):  # letters and combining marks only
            continue
        named = _script_of(ch)
        if named is None:
            continue
        letters += 1
        counts[named] = counts.get(named, 0) + 1
    if not counts:
        return {"primary": None, "scripts": {}, "letters": 0}
    primary = max(counts, key=counts.get)  # type: ignore[arg-type]
    total = sum(counts.values()) or 1
    return {
        "primary": primary,
        "scripts": {k: round(v / total, 3) for k, v in sorted(counts.items(), key=lambda kv: -kv[1])},
        "letters": letters,
    }


# Script expected for each language code (None = ambiguous, so no script check is done).
LANG_SCRIPT: dict[str, str] = {
    "ta": "Tamil",
    "te": "Telugu",
    "kn": "Kannada",
    "ml": "Malayalam",
    "gu": "Gujarati",
    "pa": "Gurmukhi",
    "or": "Odia",
    "bn": "Bengali",
    "as": "Bengali",
    "ur": "Arabic",
    "hi": "Devanagari",
    "mr": "Devanagari",
    "ne": "Devanagari",
    "sa": "Devanagari",
    "kok": "Devanagari",
    "mai": "Devanagari",
    "doi": "Devanagari",
    "brx": "Devanagari",
    "sat": "OlChiki",
    "en": "Latin",
}

_IGNORED_FILE_NAMES = {"thumbs.db", "desktop.ini"}
MAX_EXPANDED_FILES = 200


def expand_input_paths(
    paths: list[str] | list[Path], *, max_files: int = MAX_EXPANDED_FILES
) -> tuple[list[Path], list[str], list[str]]:
    """Expand files and folders into a flat, de-duplicated, sorted list of files.

    Returns (files, missing, notes). Folders are walked recursively; hidden files
    (.DS_Store, .git, ...) and Thumbs.db are skipped. `missing` holds inputs that do not exist.
    """
    files: list[Path] = []
    missing: list[str] = []
    notes: list[str] = []
    seen: set[Path] = set()
    for raw in paths:
        p = Path(raw).expanduser()
        if not p.exists():
            missing.append(str(raw))
            continue
        if p.is_dir():
            found = sorted(
                f
                for f in p.rglob("*")
                if f.is_file()
                and f.name.lower() not in _IGNORED_FILE_NAMES
                and not any(part.startswith(".") for part in f.relative_to(p).parts)
            )
            notes.append(f"Expanded folder {p.resolve()} into {len(found)} file(s).")
            candidates = found
        else:
            candidates = [p]
        for f in candidates:
            r = f.resolve()
            if r in seen:
                continue
            if len(files) >= max_files:
                notes.append(f"Input list truncated at {max_files} files.")
                return files, missing, notes
            seen.add(r)
            files.append(r)
    return files, missing, notes


def expected_script(lang: str | None) -> str | None:
    return LANG_SCRIPT.get((lang or "").strip().lower().split("-")[0])


def script_match_ratio(text: str, lang: str | None) -> float | None:
    """Share of letters written in the script expected for `lang` (None if unknown/ambiguous)."""
    expected = expected_script(lang)
    if expected is None:
        return None
    profile = detect_script(text)
    if not profile["letters"]:
        return 0.0
    return float(profile["scripts"].get(expected, 0.0))


def _normalise_for_compare(text: str) -> str:
    return "".join(ch.lower() for ch in text if unicodedata.category(ch)[0] in ("L", "M", "N"))


def text_similarity(a: str, b: str, *, max_chars: int = 3000) -> float:
    """0..1 similarity of two texts ignoring case, spaces and punctuation."""
    na, nb = _normalise_for_compare(a)[:max_chars], _normalise_for_compare(b)[:max_chars]
    if not na or not nb:
        return 0.0
    return difflib.SequenceMatcher(None, na, nb, autojunk=False).ratio()


def find_repetition(texts: list[str], *, min_repeats: int = 3) -> str | None:
    """Return a sentence/segment that repeats suspiciously often (model loop), else None."""
    counts: dict[str, int] = {}
    consecutive = 1
    previous = None
    for t in texts:
        norm = _normalise_for_compare(t)
        if len(norm) >= 8:
            consecutive = consecutive + 1 if norm == previous else 1
            if consecutive >= min_repeats:
                return t.strip()[:80]
        previous = norm
        for sent in split_sentences(t):
            ns = _normalise_for_compare(sent)
            if len(ns) >= 8:
                counts[ns] = counts.get(ns, 0) + 1
                if counts[ns] >= min_repeats:
                    return sent.strip()[:80]
    return None


def classify_path(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in PDF_EXT:
        return "pdf"
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT and ext != ".webm":
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    try:
        head = path.read_bytes()[:16]
    except OSError:
        return "unknown"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head[:8] == b"\x89PNG\r\n\x1a\n" or head[:3] == b"\xff\xd8\xff":
        return "image"
    if head[:4] == b"RIFF" or head[:3] == b"ID3":
        return "audio"
    return "unknown"


@dataclass
class AudioChunk:
    path: Path
    start: float
    end: float
    index: int

    @property
    def duration(self) -> float:
        return self.end - self.start

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "path": str(self.path),
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "duration_s": round(self.duration, 3),
        }


def probe_media(path: Path) -> dict[str, Any]:
    """Duration / stream info via ffprobe (falls back to ffmpeg -i)."""
    probe = ffprobe_bin()
    if probe:
        r = _run(
            [probe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            timeout=60,
        )
        if r.returncode == 0:
            data = json.loads(r.stdout or b"{}")
            streams = data.get("streams", [])
            a = next((s for s in streams if s.get("codec_type") == "audio"), None)
            v = next(
                (
                    s
                    for s in streams
                    if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic") != 1
                ),
                None,
            )
            dur = data.get("format", {}).get("duration")
            return {
                "duration_s": float(dur) if dur not in (None, "N/A") else None,
                "has_audio": a is not None,
                "has_video": v is not None,
                "audio_codec": a.get("codec_name") if a else None,
                "sample_rate": int(a["sample_rate"]) if a and a.get("sample_rate") else None,
                "channels": a.get("channels") if a else None,
                "container": data.get("format", {}).get("format_name"),
            }
    r = _run([ffmpeg_bin(), "-hide_banner", "-i", str(path)], timeout=60)
    err = r.stderr.decode("utf-8", "replace")
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", err)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None
    am = re.search(r"Audio: (\w+)[^\n]*?(\d+) Hz(?:, (mono|stereo))?", err)
    return {
        "duration_s": dur,
        "has_audio": am is not None,
        "has_video": bool(re.search(r"Video: (?!png|mjpeg)", err)),
        "audio_codec": am.group(1) if am else None,
        "sample_rate": int(am.group(2)) if am else None,
        "channels": {"mono": 1, "stereo": 2}.get(am.group(3) if am else "", None),
        "container": None,
    }


def inspect_media(file_path: str | Path) -> dict[str, Any]:
    """Detect file type, duration, page count and character script where applicable."""
    path = Path(file_path).expanduser()
    if not path.is_file():
        raise BodhanError(
            "file_not_found", f"File not found: {file_path}", hint="Pass an absolute or existing relative path."
        )
    kind = classify_path(path)
    info: dict[str, Any] = {
        "path": str(path.resolve()),
        "name": path.name,
        "kind": kind,
        "bytes": path.stat().st_size,
        "suffix": path.suffix.lower(),
    }
    if kind in ("audio", "video"):
        info.update(probe_media(path))
        if info.get("duration_s"):
            info["asr_chunks_estimate"] = int(info["duration_s"] // SAFE_AUDIO_CHUNK_S) + 1
    elif kind == "pdf":
        import fitz

        with fitz.open(path) as doc:
            info["pages"] = doc.page_count
            # Never return PDF text layer content — OCR is mandatory for extraction.
            info["note"] = "PDF text layers are ignored; use extract_text_ocr (indic-ocr) after pdf_to_images."
    elif kind == "image":
        from PIL import Image

        with Image.open(path) as im:
            info.update({"width": im.size[0], "height": im.size[1], "mode": im.mode, "format": im.format})
        info["suggested_tool"] = "extract_text_ocr"
    elif kind == "unknown":
        # Try reading a small text sample for script detection.
        try:
            sample = path.read_text(encoding="utf-8", errors="ignore")[:4000]
            if sample.strip():
                info["kind"] = "text"
                info["chars"] = len(sample)
                info["script"] = detect_script(sample)
                info["preview"] = sample[:200]
        except OSError:
            pass
    return info


def chunk_audio(
    file_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    max_seconds: float = SAFE_AUDIO_CHUNK_S,
) -> list[AudioChunk]:
    """Split audio longer than 28 s into safe <=30 s WAV chunks with timestamps (ffmpeg)."""
    path = Path(file_path).expanduser()
    if not path.is_file():
        raise BodhanError("file_not_found", f"File not found: {file_path}")
    max_seconds = min(max(float(max_seconds), 1.0), MAX_AUDIO_CHUNK_S)
    meta = probe_media(path)
    duration = meta.get("duration_s")
    if duration is None:
        raise BodhanError("media_error", f"Could not determine duration of {path.name}.")
    if not meta.get("has_audio"):
        raise BodhanError("media_error", f"{path.name} has no audio track.")

    out_root = Path(output_dir) if output_dir else Path(tempfile.mkdtemp(prefix="bodhan_chunks_"))
    out_root.mkdir(parents=True, exist_ok=True)

    if duration <= max_seconds:
        # Re-encode once to a predictable mono 16 kHz WAV for ASR.
        dest = out_root / f"{path.stem}_chunk_000.wav"
        r = _run(
            [
                ffmpeg_bin(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(dest),
            ]
        )
        if r.returncode != 0 or not dest.is_file():
            raise BodhanError("media_error", f"ffmpeg failed to prepare {path.name}: {(r.stderr or b'')[-200:]!r}")
        return [AudioChunk(dest, 0.0, float(duration), 0)]

    chunks: list[AudioChunk] = []
    start = 0.0
    index = 0
    while start < duration - 0.05:
        end = min(start + max_seconds, duration)
        dest = out_root / f"{path.stem}_chunk_{index:03d}.wav"
        r = _run(
            [
                ffmpeg_bin(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{start:.3f}",
                "-t",
                f"{end - start:.3f}",
                "-i",
                str(path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(dest),
            ]
        )
        if r.returncode != 0 or not dest.is_file():
            raise BodhanError(
                "media_error",
                f"ffmpeg failed to cut chunk {index} of {path.name}: {(r.stderr or b'')[-200:]!r}",
            )
        chunks.append(AudioChunk(dest, start, end, index))
        start = end
        index += 1
    return chunks


def pdf_to_images(
    file_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    dpi: int = 200,
) -> list[Path]:
    """Render each PDF page to a clean PNG with pymupdf. Never extract PDF text."""
    path = Path(file_path).expanduser()
    if not path.is_file():
        raise BodhanError("file_not_found", f"File not found: {file_path}")
    if classify_path(path) != "pdf":
        raise BodhanError("unsupported_file_type", f"{path.name} is not a PDF.", hint="Pass a .pdf path.")

    import fitz

    out_root = Path(output_dir) if output_dir else Path(tempfile.mkdtemp(prefix="bodhan_pdf_"))
    out_root.mkdir(parents=True, exist_ok=True)
    images: list[Path] = []
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    with fitz.open(path) as doc:
        for i, page in enumerate(doc):
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            dest = out_root / f"{path.stem}_page_{i + 1:03d}.png"
            pix.save(str(dest))
            images.append(dest)
    return images


def split_text_chunks(text: str, *, purpose: str = "translate") -> list[str]:
    """Split long text at sentence boundaries for indic-translate (1500) or indic-speak (400)."""
    if purpose == "speak":
        max_chars = SPEAK_MAX_CHARS
    elif purpose == "translate":
        max_chars = TRANSLATE_MAX_CHARS
    else:
        raise BodhanError("invalid_argument", f"Unknown purpose {purpose!r}; use 'translate' or 'speak'.")
    text = (text or "").strip()
    if not text:
        return []
    return pack_segments(text, max_chars)


def pack_segments(text: str, max_chars: int) -> list[str]:
    out: list[str] = []
    buf = ""
    for sent in split_sentences(text):
        pieces = [sent] if len(sent) <= max_chars else _split_long(sent, max_chars)
        for piece in pieces:
            if not buf:
                buf = piece
            elif len(buf) + 1 + len(piece) <= max_chars:
                buf = f"{buf} {piece}"
            else:
                out.append(buf)
                buf = piece
    if buf:
        out.append(buf)
    return out


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_END.split(text) if s and s.strip()]


def _split_long(sentence: str, max_chars: int) -> list[str]:
    parts: list[str] = []
    for clause in _SOFT_BREAK.split(sentence):
        if len(clause) <= max_chars:
            parts.append(clause)
            continue
        words, cur = clause.split(), ""
        for w in words:
            while len(w) > max_chars:
                if cur:
                    parts.append(cur)
                    cur = ""
                parts.append(w[:max_chars])
                w = w[max_chars:]
            if not cur:
                cur = w
            elif len(cur) + 1 + len(w) <= max_chars:
                cur = f"{cur} {w}"
            else:
                parts.append(cur)
                cur = w
        if cur:
            parts.append(cur)
    packed: list[str] = []
    for p in parts:
        if packed and len(packed[-1]) + 1 + len(p) <= max_chars:
            packed[-1] = f"{packed[-1]} {p}"
        else:
            packed.append(p)
    return packed


def merge_audio_files(paths: list[str | Path], output_path: str | Path) -> Path:
    """Concatenate audio chunks with ffmpeg and return the file that was REALLY written.

    The output container follows the extension of `output_path` (.wav copies the PCM
    stream, .mp3/.m4a/... are properly encoded). If encoding to that format fails, a WAV
    is written next to it and that WAV path is returned, so a file named .mp3 is never
    secretly a WAV.
    """
    files = [Path(p).expanduser() for p in paths]
    if not files:
        raise BodhanError("invalid_argument", "No audio files to merge.")
    for f in files:
        if not f.is_file():
            raise BodhanError("file_not_found", f"Missing audio chunk: {f}")

    dest = Path(output_path).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    wav_dest = dest.suffix.lower() in ("", ".wav")
    codec_args = ["-c", "copy"] if wav_dest else []

    def _ok(path: Path) -> bool:
        return path.is_file() and path.stat().st_size > 0

    if len(files) == 1:
        r = _run(
            [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(files[0]), *codec_args, str(dest)]
        )
        if r.returncode == 0 and _ok(dest):
            return dest
        wav_fallback = dest.with_suffix(".wav")
        shutil.copyfile(files[0], wav_fallback)
        return wav_fallback

    list_file = dest.parent / f".concat_{dest.stem}.txt"
    try:
        lines = []
        for f in files:
            escaped = str(f.resolve()).replace("'", r"'\''")
            lines.append(f"file '{escaped}'")
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        base = [
            ffmpeg_bin(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
        ]
        r = _run([*base, *codec_args, str(dest)])
        if r.returncode == 0 and _ok(dest):
            return dest
        # Fallback: re-encode everything to a consistent PCM WAV.
        wav_fallback = dest.with_suffix(".wav")
        r = _run([*base, "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(wav_fallback)])
        if r.returncode == 0 and _ok(wav_fallback):
            return wav_fallback
        raise BodhanError("media_error", f"ffmpeg concat failed: {(r.stderr or b'')[-300:]!r}")
    finally:
        try:
            list_file.unlink(missing_ok=True)
        except OSError:
            pass