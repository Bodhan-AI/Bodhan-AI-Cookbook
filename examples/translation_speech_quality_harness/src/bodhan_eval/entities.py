import re
import unicodedata


def normalize(text):
    return unicodedata.normalize("NFC", text).casefold()


def whole_phrase(phrase):
    return rf"(?<!\w){re.escape(phrase)}(?!\w)"


def check_glossary(source, translation, glossary):
    if not isinstance(glossary, dict):
        return []

    candidate = normalize(translation)
    flags = []

    for term, aliases in glossary.items():
        if not isinstance(term, str) or not term.strip():
            continue
        if not isinstance(aliases, list):
            continue

        allowed = [
            normalize(alias.strip())
            for alias in aliases
            if isinstance(alias, str) and alias.strip()
        ]
        if not allowed:
            continue

        match = re.search(whole_phrase(term.strip()), source, re.IGNORECASE)
        if match is None:
            continue
        if any(re.search(whole_phrase(alias), candidate) for alias in allowed):
            continue

        flags.append({
            "category": "entity",
            "severity": "major",
            "field": "source",
            "span": [match.start(), match.end()],
            "evidence": f"No approved rendering of {match[0]!r} appears in the translation.",
            "check": "glossary_preservation",
        })

    return flags