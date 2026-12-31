import re
import unicodedata
from collections import Counter


def numbers_in(text):
    for match in re.finditer(r"\d+", text):
        value = "".join(str(unicodedata.decimal(char)) for char in match.group())
        yield value, match


CLOCK_MINUTES = re.compile(r":(\d{2})(?![\d:])")


def comparison_numbers(text):
    for value, match in numbers_in(text):
        minutes = CLOCK_MINUTES.match(text, match.end())
        previous_char = text[match.start() - 1] if match.start() else ""
        if (
            minutes is not None
            and previous_char != ":"
            and len(value) <= 2
            and int(value) <= 23
            and int(minutes.group(1)) <= 59
        ):
            value = str(int(value))
        yield value, match


def check_numbers(source, translation):
    expected = Counter(value for value, _ in comparison_numbers(source))
    findings = []

    for value, match in comparison_numbers(translation):
        if expected[value] > 0:
            expected[value] -= 1
        else:
            findings.append({
                "category": "number",
                "field": "translation",
                "span": [match.start(), match.end()],
                "evidence": f"Unexpected number {match.group()!r} in translation.",
            })

    for value, match in comparison_numbers(source):
        if expected[value] > 0:
            expected[value] -= 1
            findings.append({
                "category": "number",
                "field": "source",
                "span": [match.start(), match.end()],
                "evidence": f"Source number {match.group()!r} is missing from translation.",
            })

    return findings