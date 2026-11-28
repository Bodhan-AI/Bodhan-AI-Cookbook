import re


FENCE_LINE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)", re.MULTILINE)
LATEX_DELIMITER = re.compile(r"(?<!\\)\\[()\[\]]")
LATEX_PAIRS = {r"\(": r"\)", r"\[": r"\]"}

TABLE_SEPARATOR_CELL = re.compile(r":?-{3,}:?")


def table_cells(line):
    """Split a pipe row, leaving escaped pipes inside their cells."""
    cells = re.split(r"(?<!\\)(?:\\\\)*\|", line.strip())
    if len(cells) == 1:
        return []
    if not cells[0].strip():
        cells.pop(0)
    if cells and not cells[-1].strip():
        cells.pop()
    return [cell.strip() for cell in cells]


def markdown_table_lines(text):
    """Keep line offsets and blank out fenced code before finding tables."""
    lines = []
    fence = None
    offset = 0

    for line in text.splitlines(keepends=True):
        marker = FENCE_LINE.match(line)
        content = line.rstrip("\r\n")

        if fence is not None:
            content = ""
            if marker:
                run, rest = marker.groups()
                if run[0] == fence[0] and len(run) >= len(fence) and not rest.strip():
                    fence = None
        elif marker:
            run, rest = marker.groups()
            if run[0] != "`" or "`" not in rest:
                fence = run
                content = ""

        lines.append((content, [offset, offset + len(content)]))
        offset += len(line)

    return lines


def markdown_tables(text):
    lines = markdown_table_lines(text)
    tables = []
    index = 0

    while index + 1 < len(lines):
        header, header_span = lines[index]
        separator, _ = lines[index + 1]
        width = len(table_cells(header))
        separator_cells = table_cells(separator)

        if (
            width < 2
            or len(separator_cells) != width
            or not all(TABLE_SEPARATOR_CELL.fullmatch(cell) for cell in separator_cells)
        ):
            index += 1
            continue

        index += 2
        body = []
        while index < len(lines):
            line, span = lines[index]
            cells = table_cells(line)
            if not cells:
                break
            body.append((len(cells), span))
            index += 1

        tables.append((width, header_span, body))

    return tables


def check_markdown_tables(source, translation):
    def finding(field, span, evidence):
        return {
            "category": "format",
            "severity": "major",
            "field": field,
            "span": span,
            "evidence": evidence,
        }

    original = markdown_tables(source)
    if not original:
        return []

    translated = markdown_tables(translation)
    if len(translated) < len(original):
        return [finding(
            "source",
            [original[0][1][0], original[-1][1][1]],
            f"Expected {len(original)} Markdown table(s), found {len(translated)}.",
        )]

    # When extra tables appear, their order may no longer match the source.
    if len(translated) != len(original):
        return []

    flags = []
    for (expected_width, _, expected_body), (width, header_span, body) in zip(
        original, translated
    ):
        if width != expected_width:
            flags.append(finding(
                "translation", header_span,
                f"Table has {width} columns; expected {expected_width}.",
            ))
            continue

        if len(body) != len(expected_body):
            flags.append(finding(
                "translation", header_span,
                f"Table has {len(body)} data rows; expected {len(expected_body)}.",
            ))

        for (expected_cells, _), (cells, span) in zip(expected_body, body):
            if cells != expected_cells:
                flags.append(finding(
                    "translation", span,
                    f"Table row has {cells} cells; expected {expected_cells}.",
                ))

    return flags
def latex_delimiters(text):
    """Find explicit math delimiters outside fenced code and inline code."""
    fence = None
    offset = 0

    for line in text.splitlines(keepends=True):
        marker = FENCE_LINE.match(line)
        if fence is not None:
            if marker:
                run, rest = marker.groups()
                if run[0] == fence[0] and len(run) >= len(fence) and not rest.strip():
                    fence = None
        elif marker:
            run, rest = marker.groups()
            if run[0] != "`" or "`" not in rest:
                fence = run
        else:
            masked = re.sub(r"(`+)([^`\r\n]+)\1", lambda m: " " * len(m[0]), line)
            for match in LATEX_DELIMITER.finditer(masked):
                yield match[0], [offset + match.start(), offset + match.end()]

        offset += len(line)


def latex_structure(text):
    blocks = []
    problems = []
    opening = None

    for token, span in latex_delimiters(text):
        if token in LATEX_PAIRS:
            if opening is not None:
                problems.append(opening[1])
            opening = (token, span)
        elif opening is not None and token == LATEX_PAIRS[opening[0]]:
            blocks.append(opening[1])
            opening = None
        else:
            problems.append(span)

    if opening is not None:
        problems.append(opening[1])

    return blocks, problems


def check_latex_delimiters(source, translation):
    source_blocks, source_problems = latex_structure(source)
    translated_blocks, translated_problems = latex_structure(translation)

    if source_problems or not source_blocks:
        return []

    if translated_problems:
        return [
            {
                "category": "format",
                "severity": "major",
                "field": "translation",
                "span": span,
                "evidence": "Unmatched LaTeX math delimiter in the translation.",
            }
            for span in translated_problems
        ]

    if len(translated_blocks) < len(source_blocks):
        evidence = (
            f"Found {len(translated_blocks)} explicit LaTeX math blocks in the "
            f"translation and {len(source_blocks)} in the source."
        )
        finding = {"category": "format", "severity": "major", "evidence": evidence}
        if len(source_blocks) == 1:
            finding.update(field="source", span=source_blocks[0])
        return [finding]

    return []

def check_markdown_fences(translation):
    opening = None

    for match in FENCE_LINE.finditer(translation):
        marker, rest = match.groups()

        if opening is None:
            # A backtick fence's language hint cannot contain backticks.
            if marker[0] == "`" and "`" in rest:
                continue
            opening = match
        else:
            opening_marker = opening.group(1)
            if (
                marker[0] == opening_marker[0]
                and len(marker) >= len(opening_marker)
                and not rest.strip()
            ):
                opening = None

    if opening is None:
        return []

    return [{
        "category": "format",
        "severity": "major",
        "field": "translation",
        "span": [opening.start(1), opening.end(1)],
        "evidence": "This Markdown code fence opens here and has no closing fence.",
    }]