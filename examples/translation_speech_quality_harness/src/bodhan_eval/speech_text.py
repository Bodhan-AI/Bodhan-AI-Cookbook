import unicodedata
import re
from difflib import SequenceMatcher

def normalized_words(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text).casefold()
    text = "".join(
        " " if unicodedata.category(char).startswith("P") else char
        for char in text
    )
    return text.split()


def word_error_rate(expected: str, transcript: str) -> float | None:
    reference = normalized_words(expected)
    observed = normalized_words(transcript)
    if not reference:
        return None

    previous = list(range(len(observed) + 1))

    for i, expected_word in enumerate(reference, start=1):
        current = [i]
        for j, observed_word in enumerate(observed, start=1):
            current.append(min(
                previous[j] + 1,                      # Delete expected word
                current[j - 1] + 1,                   # Insert observed word
                previous[j - 1] + (expected_word != observed_word),
            ))
        previous = current

    return previous[-1] / len(reference)
def words_with_spans(text: str) -> list[tuple[str, int, int]]:
    # Replace punctuation with spaces of the same length to retain offsets.
    masked = "".join(
        " " if unicodedata.category(char).startswith("P") else char
        for char in text
    )

    return [
        (
            unicodedata.normalize("NFC", match.group()).casefold(),
            match.start(),
            match.end(),
        )
        for match in re.finditer(r"\S+", masked)
    ]


def speech_differences(expected: str, transcript: str) -> list[dict]:
    reference = words_with_spans(expected)
    observed = words_with_spans(transcript)

    matcher = SequenceMatcher(
        None,
        [word for word, _, _ in reference],
        [word for word, _, _ in observed],
        autojunk=False,
    )

    differences = []
    for operation, i, j, k, end in matcher.get_opcodes():
        if operation == "equal":
            continue

        difference = {"operation": operation}

        if operation == "delete":
            difference["candidate_category"] = "speech_omission"

        if operation == "insert":
            width = end - k
            extra_words = [word for word, _, _ in observed[k:end]]
            before = [word for word, _, _ in observed[max(0, k - width):k]]
            after = [word for word, _, _ in observed[end:end + width]]

            if extra_words == before or extra_words == after:
                difference["candidate_category"] = "speech_repetition"

        if i < j:
            start, stop = reference[i][1], reference[j - 1][2]
            difference["expected_span"] = [start, stop]
            difference["expected_text"] = expected[start:stop]

        if k < end:
            start, stop = observed[k][1], observed[end - 1][2]
            difference["transcript_span"] = [start, stop]
            difference["transcript_text"] = transcript[start:stop]

        differences.append(difference)

    return differences