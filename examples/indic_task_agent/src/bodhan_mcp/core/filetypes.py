"""Identify a file's real type from its first bytes; the extension only refines text formats."""

from __future__ import annotations

import codecs
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .markdown import looks_like_markdown
from .subtitles import looks_like_subtitles

Kind = Literal["audio", "video", "image", "pdf", "text", "unknown"]


@dataclass(frozen=True)
class FileType:
    kind: Kind
    mime: str
    format: str


_FTYP_AUDIO = {b"M4A ", b"M4B ", b"M4P ", b"F4A ", b"F4B "}
_FTYP_HEIF = {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis"}
_FTYP_AVIF = {b"avif", b"avis"}
_TEXT_EXT = {
    ".srt": "srt",
    ".vtt": "vtt",
    ".md": "markdown",
    ".markdown": "markdown",
    ".json": "json",
    ".csv": "csv",
    ".tsv": "csv",
    ".html": "html",
    ".htm": "html",
    ".txt": "plain",
}


def _ft(kind: Kind, mime: str, fmt: str) -> FileType:
    return FileType(kind, mime, fmt)


def sniff_bytes(head: bytes, name: str = "") -> FileType:
    suffix = Path(name).suffix.lower()
    if head.startswith((b"RIFF", b"RF64")) and len(head) >= 12:
        sub = head[8:12]
        if sub == b"WAVE":
            return _ft("audio", "audio/wav", "wav")
        if sub == b"WEBP":
            return _ft("image", "image/webp", "webp")
        if sub == b"AVI ":
            return _ft("video", "video/x-msvideo", "avi")
    if head.startswith(b"%PDF"):
        return _ft("pdf", "application/pdf", "pdf")
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return _ft("image", "image/png", "png")
    if head.startswith(b"\xff\xd8\xff"):
        return _ft("image", "image/jpeg", "jpeg")
    if head.startswith((b"GIF87a", b"GIF89a")):
        return _ft("image", "image/gif", "gif")
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return _ft("image", "image/tiff", "tiff")
    if head.startswith(b"BM") and len(head) >= 10 and head[6:10] == b"\x00\x00\x00\x00":
        return _ft("image", "image/bmp", "bmp")
    if head.startswith(b"ID3"):
        return _ft("audio", "audio/mpeg", "mp3")
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xF6) == 0xF0:
        return _ft("audio", "audio/aac", "aac")
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return _ft("audio", "audio/mpeg", "mp3")
    if head.startswith(b"OggS"):
        if b"theora" in head[:512].lower():
            return _ft("video", "video/ogg", "ogv")
        return _ft("audio", "audio/ogg", "opus" if b"OpusHead" in head[:512] else "ogg")
    if head.startswith(b"fLaC"):
        return _ft("audio", "audio/flac", "flac")
    if head.startswith(b"#!AMR"):
        return _ft("audio", "audio/amr", "amr")
    if head.startswith(b"FORM") and head[8:12] in (b"AIFF", b"AIFC"):
        return _ft("audio", "audio/aiff", "aiff")
    if head.startswith(b"caff"):
        return _ft("audio", "audio/x-caf", "caf")
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _FTYP_AUDIO:
            return _ft("audio", "audio/mp4", "m4a")
        if brand in _FTYP_HEIF:
            return _ft("image", "image/heic", "heic")
        if brand in _FTYP_AVIF:
            return _ft("image", "image/avif", "avif")
        if brand == b"qt  ":
            return _ft("video", "video/quicktime", "mov")
        if brand.startswith(b"3g"):
            return _ft("video", "video/3gpp", "3gp")
        return _ft("video", "video/mp4", "mp4")
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        if b"webm" in head[:64]:
            return _ft("video", "video/webm", "webm")
        return _ft("video", "video/x-matroska", "mkv")
    if head.startswith(b"\x30\x26\xb2\x75\x8e\x66\xcf\x11"):
        if suffix == ".wma":
            return _ft("audio", "audio/x-ms-wma", "wma")
        return _ft("video", "video/x-ms-asf", "wmv")
    if head.startswith(b"PK\x03\x04"):
        fmt = suffix.lstrip(".") or "zip"
        return _ft("unknown", "application/zip", fmt)
    text = decode_text_head(head)
    if text is not None:
        fmt = _TEXT_EXT.get(suffix)
        if fmt is None or fmt == "plain":
            if looks_like_subtitles(text):
                fmt = "vtt" if text.lstrip("﻿").startswith("WEBVTT") else "srt"
            elif looks_like_markdown(text):
                fmt = "markdown"
            else:
                fmt = "plain"
        mime = {
            "srt": "application/x-subrip",
            "vtt": "text/vtt",
            "markdown": "text/markdown",
            "json": "application/json",
            "csv": "text/csv",
            "html": "text/html",
        }.get(fmt, "text/plain")
        return _ft("text", mime, fmt)
    return _ft("unknown", "application/octet-stream", suffix.lstrip(".") or "bin")


def decode_text_head(head: bytes) -> str | None:
    """Decode the start of a file as text, or return None if it looks binary."""
    if not head:
        return ""
    for bom, encoding in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if head.startswith(bom):
            decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
            try:
                text = decoder.decode(head, final=False)
            except UnicodeDecodeError:
                return None
            return text if _mostly_printable(text) else None
    if b"\x00" in head[:4096]:
        return None
    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    try:
        text = decoder.decode(head, final=False)
    except UnicodeDecodeError:
        return None
    return text if _mostly_printable(text) else None


def _mostly_printable(text: str) -> bool:
    if not text:
        return True
    control = sum(1 for ch in text if unicodedata.category(ch) == "Cc" and ch not in "\n\r\t\f")
    return control / len(text) < 0.01


def sniff(path: Path, head_bytes: int = 65536) -> FileType:
    with path.open("rb") as fh:
        head = fh.read(head_bytes)
    return sniff_bytes(head, path.name)
