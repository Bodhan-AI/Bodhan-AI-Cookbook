"""File references in and out: validation, optional sandboxing, safe output names.

Media always moves by path. When BODHAN_MCP_ALLOWED_DIRS is set, inputs and
outputs must live under those directories (plus the server's output directory).
"""

from __future__ import annotations

import codecs
import difflib
import re
import urllib.parse
from pathlib import Path

from ..errors import ErrorCode, ToolFailure
from ..settings import Settings
from .filetypes import sniff

# Extensions a caller may already have put in an output name ("summary.mp3"). Each tool adds the real suffix, so these
# are dropped from the name rather than doubled ("summary.mp3.ta.mp3"). No supported language code is among them.
NAME_EXTENSIONS = frozenset(
    {"md", "txt", "json", "srt", "vtt", "mp3", "wav", "ogg", "flac", "m4a", "mp4", "pdf", "png", "jpg", "jpeg"}
)


class PathPolicy:
    def __init__(self, settings: Settings) -> None:
        self.output_dir = settings.output_dir.expanduser().resolve()
        self.allowed = tuple(settings.allowed_dirs)
        self.max_bytes = settings.max_input_mb * 1024 * 1024

    def allows(self, path: Path) -> bool:
        if not self.allowed:
            return True
        roots = (*self.allowed, self.output_dir)
        return any(path == root or path.is_relative_to(root) for root in roots)

    def _not_allowed(self, path: Path, field: str) -> ToolFailure:
        return ToolFailure(
            ErrorCode.PATH_NOT_ALLOWED,
            f"`{field}` points outside the directories this server may access: {path}",
            hint="Allowed: " + ", ".join(str(p) for p in (*self.allowed, self.output_dir)),
        )

    def input_file(self, raw: object, *, field: str = "path") -> Path:
        value = "" if raw is None else str(raw).strip()
        if not value:
            raise ToolFailure(ErrorCode.INVALID_ARGUMENT, f"`{field}` is empty.", hint="Pass the path of a local file.")
        if value.startswith(("http://", "https://")):
            raise ToolFailure(
                ErrorCode.INVALID_ARGUMENT,
                f"`{field}` is a URL; only local files are supported.",
                hint="Download the file first and pass its path.",
            )
        if value.startswith("data:") or len(value) > 4096:
            raise ToolFailure(
                ErrorCode.INVALID_ARGUMENT,
                f"`{field}` looks like inline data. Media is passed by file path, never inline.",
                hint="Save the content to a file and pass its path.",
            )
        if value.startswith("file://"):
            value = urllib.parse.unquote(value[len("file://") :])
        path = Path(value).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        path = path.resolve()
        if not self.allows(path):
            raise self._not_allowed(path, field)
        if not path.exists():
            hint = "Check the path; it is resolved relative to the server's working directory."
            if path.parent.is_dir():
                close = difflib.get_close_matches(path.name, [p.name for p in path.parent.iterdir()], n=3, cutoff=0.5)
                if close:
                    hint = f"Did you mean: {', '.join(str(path.parent / c) for c in close)}?"
            raise ToolFailure(ErrorCode.FILE_NOT_FOUND, f"File not found: {path}", hint=hint)
        if path.is_dir():
            names = sorted(p.name for p in path.iterdir() if p.is_file())[:10]
            raise ToolFailure(
                ErrorCode.INVALID_ARGUMENT,
                f"`{field}` is a directory: {path}",
                hint=("Pass one file. It contains: " + ", ".join(names)) if names else "Pass one file.",
            )
        size = path.stat().st_size
        if size == 0:
            raise ToolFailure(ErrorCode.EMPTY_INPUT, f"{path.name} is empty (0 bytes).")
        if size > self.max_bytes:
            raise ToolFailure(
                ErrorCode.INPUT_TOO_LARGE,
                f"{path.name} is {size / 1e6:.0f} MB, above the {self.max_bytes / 1e6:.0f} MB limit.",
                hint="Split the file, or raise BODHAN_MAX_INPUT_MB on the server.",
            )
        return path

    def output_dir_for(self, raw: str | None) -> Path:
        directory = Path(raw).expanduser().resolve() if raw and str(raw).strip() else self.output_dir
        if raw and not self.allows(directory):
            raise self._not_allowed(directory, "output_dir")
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ToolFailure(ErrorCode.INVALID_ARGUMENT, f"Cannot create output directory {directory}: {exc}") from exc
        return directory

    @staticmethod
    def output_file(directory: Path, stem: str, suffix: str) -> Path:
        stem = ".".join(part for part in stem.split(".") if part.lower() not in NAME_EXTENSIONS)
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")[:80] or "output"
        candidate = directory / f"{safe}{suffix}"
        n = 2
        while candidate.exists():
            candidate = directory / f"{safe}-{n}{suffix}"
            n += 1
        return candidate


def decode_text(data: bytes, name: str) -> str:
    for bom, encoding in (
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ):
        if data.startswith(bom):
            return data.decode(encoding)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ToolFailure(
            ErrorCode.UNSUPPORTED_FORMAT, f"{name} is not UTF-8 text.", hint="Save the file as UTF-8 and try again."
        ) from exc


def read_text_file(path: Path) -> str:
    kind = sniff(path)
    if kind.kind != "text":
        tool = {
            "image": "ocr_document",
            "pdf": "ocr_document",
            "audio": "transcribe_audio",
            "video": "transcribe_audio",
        }
        raise ToolFailure(
            ErrorCode.UNSUPPORTED_FORMAT,
            f"{path.name} is {kind.kind} ({kind.mime}), not a text file.",
            hint=f"Use {tool[kind.kind]} to get text from it first."
            if kind.kind in tool
            else "Pass a UTF-8 text file.",
        )
    return decode_text(path.read_bytes(), path.name)


def text_input(policy: PathPolicy, text: str | None, text_path: str | None) -> tuple[str, Path | None]:
    """Exactly one of inline `text` or `text_path`. Returns (text, path or None)."""
    has_text = text is not None and str(text).strip() != ""
    has_path = text_path is not None and str(text_path).strip() != ""
    if has_text and has_path:
        raise ToolFailure(ErrorCode.INVALID_ARGUMENT, "Pass either `text` or `text_path`, not both.")
    if has_path:
        path = policy.input_file(text_path, field="text_path")
        content = read_text_file(path)
        if not content.strip():
            raise ToolFailure(ErrorCode.EMPTY_INPUT, f"{path.name} contains no text.")
        return content, path
    if not has_text:
        raise ToolFailure(
            ErrorCode.EMPTY_INPUT,
            "No text given.",
            hint="Pass `text` (short inline text) or `text_path` (a UTF-8 file, e.g. one written by another tool).",
        )
    return str(text), None
