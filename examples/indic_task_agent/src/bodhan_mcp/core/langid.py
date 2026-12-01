"""Language identification by writing system, plus helpers for Indian scripts.

Plain code, no model. Unicode script counts decide the script; where several
languages share a script (Devanagari, Bengali, Perso-Arabic) a few distinctive
letters and very common words break the tie, and the result says how sure it is.
"""

from __future__ import annotations

import bisect
import re
import unicodedata
from collections import Counter

from ..models import LanguageGuess
from .capabilities import Capabilities

_RANGES: list[tuple[int, int, str]] = sorted(
    [
        (0x0041, 0x005A, "Latin"),
        (0x0061, 0x007A, "Latin"),
        (0x00C0, 0x024F, "Latin"),
        (0x1E00, 0x1EFF, "Latin"),
        (0x0370, 0x03FF, "Greek"),
        (0x0400, 0x04FF, "Cyrillic"),
        (0x0530, 0x058F, "Armenian"),
        (0x0590, 0x05FF, "Hebrew"),
        (0x0600, 0x06FF, "Arabic"),
        (0x0750, 0x077F, "Arabic"),
        (0x08A0, 0x08FF, "Arabic"),
        (0x0900, 0x097F, "Devanagari"),
        (0x0980, 0x09FF, "Bengali"),
        (0x0A00, 0x0A7F, "Gurmukhi"),
        (0x0A80, 0x0AFF, "Gujarati"),
        (0x0B00, 0x0B7F, "Oriya"),
        (0x0B80, 0x0BFF, "Tamil"),
        (0x0C00, 0x0C7F, "Telugu"),
        (0x0C80, 0x0CFF, "Kannada"),
        (0x0D00, 0x0D7F, "Malayalam"),
        (0x0D80, 0x0DFF, "Sinhala"),
        (0x0E00, 0x0E7F, "Thai"),
        (0x0F00, 0x0FFF, "Tibetan"),
        (0x1000, 0x109F, "Myanmar"),
        (0x10A0, 0x10FF, "Georgian"),
        (0x1C50, 0x1C7F, "OlChiki"),
        (0x1CD0, 0x1CFF, "Devanagari"),
        (0x3040, 0x30FF, "Kana"),
        (0x4E00, 0x9FFF, "Han"),
        (0xA8E0, 0xA8FF, "Devanagari"),
        (0xAAE0, 0xAAFF, "MeeteiMayek"),
        (0xABC0, 0xABFF, "MeeteiMayek"),
        (0xAC00, 0xD7AF, "Hangul"),
        (0xFB50, 0xFDFF, "Arabic"),
        (0xFE70, 0xFEFF, "Arabic"),
        (0x11FC0, 0x11FFF, "Tamil"),
    ]
)
_STARTS = [r[0] for r in _RANGES]

# Scripts used to write Indian languages. Text in these scripts must come from a Bodhan model.
INDIAN_SCRIPTS = frozenset(
    {
        "Devanagari",
        "Bengali",
        "Gurmukhi",
        "Gujarati",
        "Oriya",
        "Tamil",
        "Telugu",
        "Kannada",
        "Malayalam",
        "OlChiki",
        "MeeteiMayek",
        "Arabic",
        "Sinhala",
    }
)

SCRIPT_LANGUAGES: dict[str, list[str]] = {
    "Devanagari": ["hi", "mr", "ne", "mai", "kok", "sa", "doi", "brx", "bho", "bhb", "sd", "ks-Deva"],
    "Bengali": ["bn", "as", "mni-Beng"],
    "Gurmukhi": ["pa"],
    "Gujarati": ["gu"],
    "Oriya": ["or"],
    "Tamil": ["ta"],
    "Telugu": ["te"],
    "Kannada": ["kn"],
    "Malayalam": ["ml"],
    "OlChiki": ["sat"],
    "MeeteiMayek": ["mni"],
    "Arabic": ["ur", "ks", "sd-Arab"],
    "Latin": ["en"],
}

# Scripts a correct output in each language may use (native writing).
LANGUAGE_SCRIPTS: dict[str, frozenset[str]] = {
    code: frozenset({script}) for script, codes in SCRIPT_LANGUAGES.items() for code in codes
}
LANGUAGE_SCRIPTS.update(
    {
        "sat": frozenset({"OlChiki", "Devanagari"}),
        "mni": frozenset({"MeeteiMayek", "Bengali"}),
        "sd": frozenset({"Devanagari", "Arabic"}),
    }
)

_DEVANAGARI_WORDS: dict[str, set[str]] = {
    "hi": {
        "है",
        "हैं",
        "और",
        "का",
        "की",
        "के",
        "में",
        "से",
        "को",
        "यह",
        "वह",
        "नहीं",
        "था",
        "थी",
        "थे",
        "पर",
        "भी",
        "कि",
        "लिए",
        "हम",
        "आप",
        "रहा",
        "गया",
    },
    "mr": {
        "आहे",
        "आहेत",
        "आणि",
        "नाही",
        "हे",
        "ही",
        "या",
        "आम्ही",
        "तुम्ही",
        "होते",
        "होता",
        "केले",
        "करून",
        "मध्ये",
        "पण",
        "त्या",
        "आपण",
        "असे",
        "ते",
    },
    "ne": {
        "छ",
        "छन्",
        "हो",
        "र",
        "को",
        "मा",
        "गर्न",
        "भएको",
        "पनि",
        "यो",
        "त्यो",
        "थियो",
        "गरेको",
        "हुन्छ",
        "छैन",
        "हामी",
        "तपाईं",
    },
    "sa": {"अस्ति", "च", "इति", "तु", "एव", "सः", "अहम्", "भवति", "सन्ति", "तत्", "अपि", "वा", "यत्"},
    "mai": {"अछि", "छल", "अहाँ", "एकटा", "सेहो", "केँ"},
    "kok": {"आसा", "आनी", "हांव", "तुमी", "जाल्यार", "म्हळ्यार", "नात"},
    "bho": {"बा", "बाड़े", "रउआ", "रहल", "हमनी"},
}
_ENGLISH_WORDS = {
    "the",
    "and",
    "is",
    "of",
    "to",
    "in",
    "a",
    "that",
    "it",
    "for",
    "you",
    "with",
    "on",
    "this",
    "are",
    "was",
    "be",
    "as",
    "at",
    "by",
    "we",
    "from",
    "have",
    "or",
    "an",
    "not",
}
_ASSAMESE_LETTERS = set("ৰৱ")  # ৰ ৱ
_SINDHI_LETTERS = set("ڄڃڇڊڌڍڏڙڦڳڱٻڀٽٺ")
_KASHMIRI_LETTERS = set("ٲٳۄؠۆێ")


def char_script(ch: str) -> str | None:
    cp = ord(ch)
    i = bisect.bisect_right(_STARTS, cp) - 1
    if i >= 0 and _RANGES[i][0] <= cp <= _RANGES[i][1]:
        return _RANGES[i][2]
    return None


def _is_script_char(ch: str) -> bool:
    return ch.isalpha() or unicodedata.category(ch) in ("Mn", "Mc")


def script_counts(text: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for ch in text:
        if _is_script_char(ch) and (script := char_script(ch)):
            counts[script] += 1
    return counts


def dominant_script(text: str) -> tuple[str | None, float]:
    counts = script_counts(text)
    total = sum(counts.values())
    if not total:
        return None, 0.0
    script, n = counts.most_common(1)[0]
    return script, n / total


def contains_indian_script(text: str) -> bool:
    return any(char_script(ch) in INDIAN_SCRIPTS for ch in text if _is_script_char(ch))


def indian_script_words(text: str) -> list[str]:
    """Words (whitespace-separated, edge punctuation stripped) containing Indian-script letters."""
    words = []
    for token in text.split():
        token = token.strip(".,;:!?\"'()[]{}«»“”‘’।॥۔،؟-—–")
        if token and contains_indian_script(token):
            words.append(token)
    return words


def script_ratio(text: str, code: str, script_mode: str = "native") -> float:
    """Share of letters written in a script appropriate for `code` (1.0 when there are no letters)."""
    counts = script_counts(text)
    total = sum(counts.values())
    if not total:
        return 1.0
    native = LANGUAGE_SCRIPTS.get(code, frozenset())
    if script_mode == "roman":
        allowed = frozenset({"Latin"})
    elif script_mode == "codemix":
        allowed = native | {"Latin"}
    else:
        allowed = native
    return sum(n for script, n in counts.items() if script in allowed) / total


def normalize_digits(text: str) -> str:
    """Map every decimal digit (०, ௧, ٣, ...) to its ASCII form."""
    out = []
    for ch in text:
        if ch.isascii() or not ch.isdigit():
            out.append(ch)
            continue
        value = unicodedata.decimal(ch, None)
        out.append(str(value) if value is not None else ch)
    return "".join(out)


def extract_numbers(text: str) -> list[str]:
    """Digit sequences in the text (separators removed), after digit normalisation."""
    return [re.sub(r"\D", "", m) for m in re.findall(r"\d+(?:[.,:/]\d+)*", normalize_digits(text))]


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[\s।॥.,;:!?\"'()\[\]{}]+", text) if t]


def guess_language(text: str, hint: str | None = None) -> LanguageGuess:
    caps = Capabilities.load()
    counts = script_counts(text)
    total = sum(counts.values())
    if not total:
        return LanguageGuess(note="No letters found.")
    script, n = counts.most_common(1)[0]
    share = n / total
    candidates = SCRIPT_LANGUAGES.get(script, [])

    if hint and (hint_ref := caps.normalize(hint)) and script in LANGUAGE_SCRIPTS.get(hint_ref.code, frozenset()):
        return LanguageGuess(
            code=hint_ref.code,
            name=caps.name(hint_ref.code),
            script=script,
            confidence=round(min(0.98, 0.75 + 0.25 * share), 2),
            alternatives=[c for c in candidates if c != hint_ref.code],
            method="hint",
        )
    if not candidates:
        return LanguageGuess(
            script=script,
            confidence=round(share, 2),
            note=f"{script} script is not used by any language Bodhan supports.",
        )
    if len(candidates) == 1 and script != "Latin":
        code = candidates[0]
        return LanguageGuess(code=code, name=caps.name(code), script=script, confidence=round(min(0.98, share), 2))

    code, confidence, method, note = _disambiguate(script, text)
    return LanguageGuess(
        code=code,
        name=caps.name(code),
        script=script,
        confidence=round(confidence * share, 2),
        alternatives=[c for c in candidates if c != code],
        method=method,
        note=note,
    )


def _disambiguate(script: str, text: str) -> tuple[str, float, str, str | None]:
    if script == "Bengali":
        if any(ch in _ASSAMESE_LETTERS for ch in text):
            return "as", 0.9, "script+letters", None
        return "bn", 0.8, "script", "Assamese and Manipuri also use this script."
    if script == "Arabic":
        if any(ch in _SINDHI_LETTERS for ch in text):
            return "sd-Arab", 0.85, "script+letters", None
        if any(ch in _KASHMIRI_LETTERS for ch in text):
            return "ks", 0.8, "script+letters", None
        return "ur", 0.75, "script", "Kashmiri and Sindhi also use Perso-Arabic script."
    if script == "Latin":
        tokens = [t.lower() for t in _tokens(text)]
        if not tokens:
            return "en", 0.5, "script", None
        ratio = sum(t in _ENGLISH_WORDS for t in tokens) / len(tokens)
        if ratio >= 0.08:
            return "en", 0.92, "script+words", None
        return (
            "en",
            0.5,
            "script",
            "Latin script, but few common English words: may be romanised text or another language.",
        )
    # Devanagari
    tokens = _tokens(text)
    scores = {lang: sum(t in words for t in tokens) for lang, words in _DEVANAGARI_WORDS.items()}
    if "ळ" in text:
        scores["mr"] += 2
        scores["kok"] += 1
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (top, top_score), (_, second) = ranked[0], ranked[1]
    if top_score == 0:
        return (
            "hi",
            0.45,
            "script",
            "Devanagari is shared by many languages; no distinctive words found, Hindi assumed.",
        )
    margin = (top_score - second) / (top_score + 1)
    return top, min(0.95, 0.6 + 0.4 * margin), "script+words", None
