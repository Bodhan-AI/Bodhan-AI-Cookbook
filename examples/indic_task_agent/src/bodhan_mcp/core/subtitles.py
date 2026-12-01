"""Timed segments to SRT/VTT cues: line length, cue duration and timing rules in one place."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass


@dataclass
class Cue:
    start: float
    end: float
    text: str


_TS = r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
_CUE_TIME = re.compile(rf"{_TS}\s*-->\s*{_TS}")


def _seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def looks_like_subtitles(text: str) -> bool:
    return bool(_CUE_TIME.search(text[:4000]))


def parse_subtitles(text: str) -> list[Cue]:
    """Parse SRT or WebVTT text into cues (styling and cue settings are dropped)."""
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = [line for line in block.split("\n") if line.strip()]
        for i, line in enumerate(lines):
            if m := _CUE_TIME.search(line):
                body = " ".join(re.sub(r"<[^>]+>", "", t).strip() for t in lines[i + 1 :])
                cues.append(Cue(_seconds(*m.groups()[:4]), _seconds(*m.groups()[4:]), body.strip()))
                break
    return cues


def format_timestamp(seconds: float, sep: str = ",") -> str:
    ms_total = max(0, round(seconds * 1000))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def render_srt(cues: list[Cue]) -> str:
    blocks = [
        f"{i}\n{format_timestamp(c.start)} --> {format_timestamp(c.end)}\n{c.text}" for i, c in enumerate(cues, start=1)
    ]
    return "\n\n".join(blocks) + "\n"


def render_vtt(cues: list[Cue]) -> str:
    blocks = [f"{format_timestamp(c.start, '.')} --> {format_timestamp(c.end, '.')}\n{c.text}" for c in cues]
    return "WEBVTT\n\n" + "\n\n".join(blocks) + "\n"


def wrap_lines(text: str, max_chars: int, max_lines: int) -> str:
    """Break a cue's text into at most `max_lines` balanced lines of at most `max_chars` where possible."""
    words = text.split()
    if len(text) <= max_chars or len(words) < 2:
        return text
    if max_lines == 2:
        best, best_score = None, math.inf
        for k in range(1, len(words)):
            a, b = " ".join(words[:k]), " ".join(words[k:])
            score = max(len(a), len(b)) + (1000 if max(len(a), len(b)) > max_chars else 0)
            if score < best_score:
                best, best_score = f"{a}\n{b}", score
        return best or text
    lines, current = [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) > max_chars and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    lines.append(current)
    return "\n".join(lines)


def _split_words(text: str, parts: int) -> list[str]:
    """Split text into `parts` word groups of roughly equal character length."""
    words = text.split()
    parts = max(1, min(parts, len(words)))
    target = len(text) / parts
    groups, current = [], []
    for word in words:
        current.append(word)
        remaining_groups = parts - len(groups) - 1
        if remaining_groups > 0 and len(" ".join(current)) >= target and len(words) - sum(map(len, groups)) > 0:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return [" ".join(g) for g in groups if g]


def build_cues(
    segments: list[dict],
    *,
    max_chars_per_line: int = 42,
    max_lines: int = 2,
    max_cue_seconds: float = 7.0,
    min_cue_seconds: float = 1.0,
    gap_seconds: float = 0.05,
) -> list[Cue]:
    """Turn timed segments ({start, end, text}) into readable, non-overlapping cues."""
    capacity = max_chars_per_line * max_lines
    cues: list[Cue] = []
    for seg in sorted(segments, key=lambda s: float(s["start"])):
        text = re.sub(r"\s+", " ", str(seg.get("text", ""))).strip()
        start, end = float(seg["start"]), float(seg["end"])
        if not text or end <= start:
            continue
        parts = max(math.ceil(len(text) / capacity), math.ceil((end - start) / max_cue_seconds), 1)
        pieces = _split_words(text, parts)
        total_chars = sum(len(p) for p in pieces) or 1
        t = start
        for piece in pieces:
            length = (end - start) * len(piece) / total_chars
            cues.append(Cue(t, t + length, wrap_lines(piece, max_chars_per_line, max_lines)))
            t += length
    # Enforce ordering, gaps and minimum durations.
    for i, cue in enumerate(cues):
        if i and cue.start < cues[i - 1].end + gap_seconds:
            cue.start = cues[i - 1].end + gap_seconds
        next_start = cues[i + 1].start if i + 1 < len(cues) else math.inf
        if cue.end - cue.start < min_cue_seconds:
            cue.end = min(cue.start + min_cue_seconds, next_start - gap_seconds)
        if cue.end <= cue.start:
            cue.end = cue.start + 0.3
    return cues


def validate_cues(cues: list[Cue], max_chars_per_line: int = 42, max_lines: int = 2) -> list[str]:
    issues = []
    for i, cue in enumerate(cues, start=1):
        if not cue.text.strip():
            issues.append(f"cue {i} is empty")
        if cue.end <= cue.start:
            issues.append(f"cue {i} ends before it starts")
        if i > 1 and cue.start < cues[i - 2].end:
            issues.append(f"cue {i} overlaps cue {i - 1}")
        lines = cue.text.split("\n")
        if len(lines) > max_lines:
            issues.append(f"cue {i} has {len(lines)} lines")
        if any(len(line) > max_chars_per_line + 12 for line in lines):
            issues.append(f"cue {i} has a very long line")
    return issues
