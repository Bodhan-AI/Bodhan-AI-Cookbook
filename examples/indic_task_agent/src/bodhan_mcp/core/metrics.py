"""Text comparison for verification: normalised CER, length ratios, repetition detection."""

from __future__ import annotations

import unicodedata

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from .langid import normalize_digits

# Differences that speech recognition introduces without changing the words.
_FOLD = {
    "़": "",  # Devanagari nukta
    "়": "",
    "਼": "",
    "઼": "",
    "଼": "",
    "಼": "",
    "ँ": "ं",  # chandrabindu -> anusvara
    "ঁ": "ং",
    "‌": "",  # ZWNJ
    "‍": "",  # ZWJ
    " ": " ",
}


def normalize_for_compare(text: str, drop_digits: bool = False) -> str:
    text = normalize_digits(unicodedata.normalize("NFD", text)).lower()
    out: list[str] = []
    for ch in text:
        if ch in _FOLD:
            out.append(_FOLD[ch])
            continue
        category = unicodedata.category(ch)
        if category[0] in "PSZ" or (drop_digits and ch.isdigit()):
            out.append(" ")
            continue
        out.append(ch)
    return " ".join(unicodedata.normalize("NFC", "".join(out)).split())


def cer(reference: str, hypothesis: str, drop_digits: bool = False) -> float:
    """Character error rate on normalised text, spaces ignored, capped at 1.0."""
    ref = normalize_for_compare(reference, drop_digits).replace(" ", "")
    hyp = normalize_for_compare(hypothesis, drop_digits).replace(" ", "")
    if not ref:
        return 0.0 if not hyp else 1.0
    return min(1.0, Levenshtein.distance(ref, hyp) / len(ref))


def length_ratio(reference: str, hypothesis: str) -> float:
    ref = normalize_for_compare(reference).replace(" ", "")
    hyp = normalize_for_compare(hypothesis).replace(" ", "")
    return len(hyp) / max(1, len(ref))


def similarity(a: str, b: str) -> float:
    """Order-insensitive word overlap in [0, 1]; used to compare a back-translation with its source."""
    return fuzz.token_set_ratio(normalize_for_compare(a), normalize_for_compare(b)) / 100.0


def collapse_repeats(text: str, max_repeats: int = 2) -> str:
    """Drop runs of the same word or phrase beyond `max_repeats` (a model loop), keeping the original words."""
    words = text.split()
    out: list[str] = []
    i = 0
    while i < len(words):
        collapsed = False
        for n in range(1, 7):  # smallest period first: "a a a a a a" is one word looping, not a 3-word phrase
            gram = words[i : i + n]
            if len(gram) < n:
                continue
            reps, j = 1, i + n
            while [w.strip(".,!?।") for w in words[j : j + n]] == [w.strip(".,!?।") for w in gram]:
                reps += 1
                j += n
            if reps > max_repeats + 1:
                for _ in range(max_repeats):
                    out.extend(gram)
                i = j
                collapsed = True
                break
        if not collapsed:
            out.append(words[i])
            i += 1
    return " ".join(out)


def looks_repetitive(text: str) -> bool:
    """True for the loops speech models fall into: a word or phrase repeated over and over."""
    words = normalize_for_compare(text).split()
    if len(words) >= 40 and len(set(words)) / len(words) < 0.2:
        return True
    for n in range(1, 7):
        needed = 5 if n == 1 else 4
        if len(words) < n * needed:
            continue
        i = 0
        while i + n * needed <= len(words):
            gram = words[i : i + n]
            reps, j = 1, i + n
            while words[j : j + n] == gram:
                reps += 1
                j += n
            if reps >= needed:
                return True
            i += 1
    return False
