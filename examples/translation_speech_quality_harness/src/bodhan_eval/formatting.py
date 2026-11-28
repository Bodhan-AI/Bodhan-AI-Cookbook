import re


FENCE_LINE = re.compile(r"^ {0,3}(`{3,}|~{3,})([^\r\n]*)", re.MULTILINE)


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