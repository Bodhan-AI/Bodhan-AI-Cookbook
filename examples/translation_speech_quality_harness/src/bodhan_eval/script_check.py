import re
import unicodedata
from collections import Counter

from .formatting import markdown_table_lines


EXPECTED_SCRIPT = {
    "hi": "DEVANAGARI", "mr": "DEVANAGARI", "ne": "DEVANAGARI",
    "bn": "BENGALI", "as": "BENGALI",
    "ta": "TAMIL", "te": "TELUGU", "kn": "KANNADA", "ml": "MALAYALAM",
    "gu": "GUJARATI", "pa": "GURMUKHI", "or": "ORIYA", "ur": "ARABIC",
}
KNOWN_SCRIPTS = set(EXPECTED_SCRIPT.values())
IGNORED_TEXT = re.compile(
    r"(`+)[^`\r\n]+\1|https?://\S+|(?<=\]\()[^)]+\)"
)


def prose_lines(text):
    for line, span in markdown_table_lines(text):
        masked = IGNORED_TEXT.sub(lambda match: " " * len(match[0]), line)
        yield masked, span[0]


def english_words(text):
    return [
        word.lower()
        for line, _ in prose_lines(text)
        for word in re.findall(r"[A-Za-z]+", line)
    ]


def check_script(source, translation, language):
    expected = EXPECTED_SCRIPT.get(language)
    if expected is None:
        return None

    letters = [
        (unicodedata.name(char, "").split(" ", 1)[0], offset + index)
        for line, offset in prose_lines(translation)
        for index, char in enumerate(line)
        if char.isalpha()
    ]
    counts = Counter(script for script, _ in letters)
    if counts[expected]:
        return []

    source_words = english_words(source)
    target_words = english_words(translation)

    if len(source_words) >= 4 and source_words == target_words:
        matched_script = "LATIN"
        evidence = "The translation repeats the English source with no letters in the expected script."
    else:
        other_scripts = [
            (count, script)
            for script, count in counts.items()
            if script in KNOWN_SCRIPTS
        ]
        if not other_scripts:
            return []

        count, matched_script = max(other_scripts)
        if count < 8 or count * 5 < len(letters) * 4:
            return []

        evidence = f"Expected {expected} script, but the passage mainly uses {matched_script}."

    positions = [position for script, position in letters if script == matched_script]
    start = positions[0]
    end = positions[-1] + 1

    while end < len(translation) and unicodedata.category(translation[end]).startswith("M"):
        end += 1

    return [{
        "category": "wrong_language_or_script",
        "severity": "major",
        "field": "translation",
        "span": [start, end],
        "evidence": evidence,
        "check": "script_preservation",
    }]