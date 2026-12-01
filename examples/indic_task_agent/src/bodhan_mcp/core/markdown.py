"""Block-level Markdown handling, so translation changes words and never structure.

`parse` splits a document into blocks (headings, paragraphs, list items, tables,
code, HTML, ...). `units` lists the translatable text inside them - table cells
individually - and `apply` + `render` put translations back into the same
skeleton, so a table keeps its rows, columns and separator exactly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .textseg import has_letters

_HEADING = re.compile(r"^(\s{0,3}#{1,6}\s+)(.*?)(\s+#+\s*)?$")
_LIST = re.compile(r"^(\s*(?:[-*+]|\d{1,3}[.)])\s+(?:\[[ xX]\]\s+)?)(.*)$")
_QUOTE = re.compile(r"^(\s{0,3}(?:>\s?)+)(.*)$")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_HR = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_COMMENT = re.compile(r"^\s*<!--.*-->\s*$")
_IMAGE = re.compile(r"^\s*!\[[^\]]*\]\([^)]*\)\s*$")
_HTML = re.compile(
    r"^\s*</?(table|thead|tbody|tr|td|th|div|p|ul|ol|li|figure|section|span|br|img|h[1-6])\b", re.IGNORECASE
)
_HTML_TEXT = re.compile(r">([^<>]+)<")
_MD_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")


@dataclass
class Block:
    kind: str  # heading | paragraph | list_item | quote | table | code | html | hr | comment | image | blank
    lines: list[str]
    prefix: str = ""
    text: str = ""
    suffix: str = ""
    rows: list[list[str]] = field(default_factory=list)  # table rows, separator excluded
    separator: str = ""  # the table's |---| line, kept verbatim
    out_text: str | None = None
    out_rows: list[list[str]] | None = None
    out_raw: str | None = None


@dataclass(frozen=True)
class Unit:
    block: int
    kind: str  # text | cell | html
    text: str
    row: int = -1
    col: int = -1
    span: tuple[int, int] = (0, 0)


def split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", s)]


def render_row(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _starts_block(lines: list[str], i: int) -> bool:
    line = lines[i]
    return bool(
        not line.strip()
        or _HEADING.match(line)
        or _LIST.match(line)
        or _QUOTE.match(line)
        or _FENCE.match(line)
        or _HR.match(line)
        or _COMMENT.match(line)
        or _IMAGE.match(line)
        or _HTML.match(line)
        or _is_table_start(lines, i)
    )


def _is_table_start(lines: list[str], i: int) -> bool:
    return "|" in lines[i] and i + 1 < len(lines) and bool(_TABLE_SEP.match(lines[i + 1]))


def parse(md: str) -> list[Block]:
    lines = md.replace("\r\n", "\n").split("\n")
    blocks: list[Block] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            blocks.append(Block("blank", [line]))
            i += 1
        elif _FENCE.match(line):
            fence = _FENCE.match(line).group(1)  # type: ignore[union-attr]
            j = i + 1
            while j < n and not lines[j].strip().startswith(fence):
                j += 1
            blocks.append(Block("code", lines[i : j + 1]))
            i = j + 1
        elif _is_table_start(lines, i):
            j = i + 2
            while j < n and lines[j].strip() and "|" in lines[j]:
                j += 1
            rows = [split_row(lines[i])] + [split_row(row) for row in lines[i + 2 : j]]
            blocks.append(Block("table", lines[i:j], rows=rows, separator=lines[i + 1]))
            i = j
        elif _MD_TABLE_ROW.match(line):
            # Pipe rows without a separator line: still a grid, keep cells intact.
            j = i
            while j < n and _MD_TABLE_ROW.match(lines[j]):
                j += 1
            blocks.append(Block("table", lines[i:j], rows=[split_row(row) for row in lines[i:j]]))
            i = j
        elif _COMMENT.match(line) or _IMAGE.match(line) or _HR.match(line):
            kind = "comment" if _COMMENT.match(line) else "image" if _IMAGE.match(line) else "hr"
            blocks.append(Block(kind, [line]))
            i += 1
        elif _HTML.match(line):
            j = i + 1
            while j < n and lines[j].strip():
                j += 1
            blocks.append(Block("html", lines[i:j]))
            i = j
        elif m := _HEADING.match(line):
            blocks.append(Block("heading", [line], prefix=m[1], text=m[2], suffix=m[3] or ""))
            i += 1
        elif m := _LIST.match(line):
            j = i + 1
            text = m[2]
            while j < n and lines[j].startswith(("  ", "\t")) and lines[j].strip() and not _starts_block(lines, j):
                text += " " + lines[j].strip()
                j += 1
            blocks.append(Block("list_item", lines[i:j], prefix=m[1], text=text))
            i = j
        elif m := _QUOTE.match(line):
            blocks.append(Block("quote", [line], prefix=m[1], text=m[2]))
            i += 1
        else:
            j = i + 1
            while j < n and not _starts_block(lines, j):
                j += 1
            paragraph = lines[i:j]
            blocks.append(Block("paragraph", paragraph, text=" ".join(p.strip() for p in paragraph)))
            i = j
    return blocks


def units(blocks: list[Block]) -> list[Unit]:
    out: list[Unit] = []
    for b_index, block in enumerate(blocks):
        if block.kind in ("heading", "paragraph", "list_item", "quote"):
            if has_letters(block.text):
                out.append(Unit(b_index, "text", block.text))
        elif block.kind == "table":
            for r, row in enumerate(block.rows):
                for c, cell in enumerate(row):
                    if has_letters(cell):
                        out.append(Unit(b_index, "cell", cell, row=r, col=c))
        elif block.kind == "html":
            raw = "\n".join(block.lines)
            for m in _HTML_TEXT.finditer(raw):
                if has_letters(m.group(1)):
                    out.append(Unit(b_index, "html", m.group(1).strip(), span=m.span(1)))
    return out


def apply(blocks: list[Block], unit_list: list[Unit], translations: list[str]) -> None:
    """Write translations (aligned with `unit_list`) into the blocks."""
    html_edits: dict[int, list[tuple[tuple[int, int], str]]] = {}
    for unit, translated in zip(unit_list, translations, strict=True):
        block = blocks[unit.block]
        if unit.kind == "text":
            block.out_text = translated
        elif unit.kind == "cell":
            if block.out_rows is None:
                block.out_rows = [list(row) for row in block.rows]
            block.out_rows[unit.row][unit.col] = translated.replace("|", "\\|").replace("\n", " ")
        else:
            html_edits.setdefault(unit.block, []).append((unit.span, translated))
    for b_index, edits in html_edits.items():
        raw = "\n".join(blocks[b_index].lines)
        for (start, end), translated in sorted(edits, key=lambda e: e[0][0], reverse=True):
            raw = raw[:start] + translated + raw[end:]
        blocks[b_index].out_raw = raw


def render(blocks: list[Block], translated: bool = True) -> str:
    out: list[str] = []
    for block in blocks:
        if block.kind in ("heading", "list_item", "quote") and translated and block.out_text is not None:
            out.append(f"{block.prefix}{block.out_text}{block.suffix}")
        elif block.kind == "paragraph" and translated and block.out_text is not None:
            out.append(block.out_text)
        elif block.kind == "table" and translated and block.out_rows is not None:
            rendered = [render_row(row) for row in block.out_rows]
            if block.separator:
                rendered.insert(1, block.separator)
            out.extend(rendered)
        elif block.kind == "html" and translated and block.out_raw is not None:
            out.append(block.out_raw)
        else:
            out.extend(block.lines)
    return "\n".join(out)


def table_shapes(blocks: list[Block], translated: bool = False) -> list[tuple[int, int]]:
    shapes = []
    for block in blocks:
        if block.kind == "table":
            rows = block.out_rows if translated and block.out_rows is not None else block.rows
            shapes.append((len(rows), max((len(r) for r in rows), default=0)))
    return shapes


def looks_like_markdown(text: str) -> bool:
    lines = text.split("\n")
    return (
        any(
            _HEADING.match(line) or _TABLE_SEP.match(line) or _FENCE.match(line) or _MD_TABLE_ROW.match(line)
            for line in lines
        )
        or sum(bool(_LIST.match(line)) for line in lines) >= 2
    )


def to_speech_text(md: str) -> str:
    """Plain prose for TTS: markup removed, table rows read as comma-separated sentences."""
    paragraphs: list[str] = []
    for block in parse(md):
        if block.kind in ("heading", "list_item", "quote", "paragraph"):
            text = _strip_inline(block.text)
            if text:
                paragraphs.append(text if re.search(r"[.!?।॥۔؟:]$", text) else text + ".")
        elif block.kind == "table":
            for row in block.rows:
                cells = [_strip_inline(c) for c in row if has_letters(c) or any(ch.isdigit() for ch in c)]
                if cells:
                    paragraphs.append(", ".join(cells) + ".")
        elif block.kind == "html":
            text = _strip_inline(re.sub(r"<[^>]+>", " ", "\n".join(block.lines)))
            if text:
                paragraphs.append(text)
    return "\n\n".join(paragraphs)


def _strip_inline(text: str) -> str:
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__|\*|_|`|~~)", "", text)
    return re.sub(r"\s+", " ", text).strip()
