"""Splitting text into model-sized pieces at natural boundaries.

Sentence ends cover Latin punctuation plus the danda (।), double danda (॥),
the Urdu full stop (۔) and the Arabic question mark (؟). Nothing is ever
dropped: joining the pieces back gives the original text, modulo whitespace.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_SENTENCE_END = re.compile(r"[.!?।॥۔؟]+[\"'”’)\]]*(?=\s|$)")
_CLAUSE_END = re.compile(r"[,;:،—–]+(?=\s)")


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def split_paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def split_sentences(text: str) -> list[str]:
    text = re.sub(r"\s*\n\s*", " ", text.strip())
    out: list[str] = []
    start = 0
    for m in _SENTENCE_END.finditer(text):
        piece = text[start : m.end()].strip()
        if piece:
            out.append(piece)
        start = m.end()
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return out


def _split_at(pattern: re.Pattern[str], text: str) -> list[str]:
    pieces, start = [], 0
    for m in pattern.finditer(text):
        pieces.append(text[start : m.end()].strip())
        start = m.end()
    pieces.append(text[start:].strip())
    return [p for p in pieces if p]


def split_to_fit(text: str, max_chars: int) -> list[str]:
    """Split one piece of text so every part is at most `max_chars`, preferring sentence, then clause, then word breaks."""
    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []
    for splitter in (split_sentences, lambda t: _split_at(_CLAUSE_END, t)):
        parts = splitter(text)
        if len(parts) > 1:
            return [q for p in pack(parts, max_chars) for q in split_to_fit(p, max_chars)]
    words, out, current = text.split(), [], ""
    for word in words:
        while len(word) > max_chars:  # a single enormous token: hard cut
            if current:
                out.append(current)
                current = ""
            out.append(word[:max_chars])
            word = word[max_chars:]
        candidate = f"{current} {word}".strip()
        if len(candidate) > max_chars:
            out.append(current)
            current = word
        else:
            current = candidate
    if current:
        out.append(current)
    return out


def pack(pieces: list[str], max_chars: int, sep: str = " ") -> list[str]:
    """Greedily join consecutive pieces while the result stays within `max_chars`."""
    out: list[str] = []
    current = ""
    for piece in pieces:
        if not piece:
            continue
        candidate = f"{current}{sep}{piece}" if current else piece
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            out.append(current)
        current = piece
    if current:
        out.append(current)
    return out


@dataclass(frozen=True)
class SpeechChunk:
    text: str
    pause_after_ms: int
    paragraph: int


def chunk_for_speech(
    text: str, max_chars: int, sentence_pause_ms: int = 250, paragraph_pause_ms: int = 650
) -> list[SpeechChunk]:
    """Sentence-aligned chunks for TTS, with the pause to insert after each one."""
    chunks: list[SpeechChunk] = []
    paragraphs = split_paragraphs(normalize_text(text))
    for p_index, paragraph in enumerate(paragraphs):
        sentences = [s for sentence in split_sentences(paragraph) for s in split_to_fit(sentence, max_chars)]
        packed = pack(sentences, max_chars)
        for i, piece in enumerate(packed):
            last_in_paragraph = i == len(packed) - 1
            pause = paragraph_pause_ms if last_in_paragraph else sentence_pause_ms
            chunks.append(SpeechChunk(piece, pause, p_index))
    if chunks:
        chunks[-1] = SpeechChunk(chunks[-1].text, 0, chunks[-1].paragraph)
    return chunks


def chunk_for_translation(text: str, max_chars: int) -> list[str]:
    """Pieces of one paragraph (or cell, or segment), each within `max_chars`."""
    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []
    return pack([s for sentence in split_sentences(text) for s in split_to_fit(sentence, max_chars)], max_chars)


def has_letters(text: str) -> bool:
    return any(ch.isalpha() for ch in text)


def word_count(text: str) -> int:
    return len(text.split())


def preview(text: str, limit: int = 240) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"
