"""Spoken answer (indic-transcribe text, any language) -> the value to write on the form.

Rule-first and language-agnostic: digits in any Indic script are read directly; anything spoken in
words is translated to English with indic-translate and parsed there (one parser instead of 22).
"""
from __future__ import annotations

import difflib
import re
import unicodedata

from .indic_numbers import localised_english
from .script_policy import write_text

ONES = {"zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
        "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
            "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
            "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
            "twentieth": 20, "thirtieth": 30}
SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "lac": 100000, "lacs": 100000,
          "lake": 100000, "lack": 100000,  # how STT + translation often spell "lakh"
          "million": 1000000, "crore": 10000000, "crores": 10000000}
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                           "september", "october", "november", "december"])}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
MONTHS["sept"] = 9


# ---------------------------------------------------------------------------------------- numbers
def to_ascii_digits(s: str) -> str:
    """'௧௨' / '१२' / '১২' -> '12'. Every Unicode decimal digit maps to its ASCII value."""
    return "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() and not ch.isascii() else ch for ch in s)


def _tokens(text_en: str) -> list[str]:
    t = text_en.lower().replace("-", " ").replace(",", " ")
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t)
    return [w for w in re.split(r"[^a-z0-9]+", t) if w and w not in ("and", "the", "of", "a", "is", "it", "my")]


def words_to_number(words: list[str]) -> int | None:
    """English number words -> int ('eighty five thousand' -> 85000). None if nothing numeric."""
    total, current, seen = 0, 0, False
    for w in words:
        if w.isdigit():
            current += int(w)
            seen = True
        elif w in ONES or w in ORDINALS:
            current += ONES.get(w, ORDINALS.get(w, 0))
            seen = True
        elif w in TENS:
            current += TENS[w]
            seen = True
        elif w in SCALES:
            current = max(current, 1) * SCALES[w]
            if SCALES[w] >= 1000:
                total, current = total + current, 0
            seen = True
        elif seen:
            break
    return total + current if seen else None


def digit_string(text: str) -> str:
    """Phone/PIN style: every digit or digit word becomes one digit ('nine eight 7 6' -> '9876')."""
    out = []
    for w in _tokens(to_ascii_digits(text)):
        if w.isdigit():
            out.append(w)
        elif w in ONES and ONES[w] < 10:
            out.append(str(ONES[w]))
        elif w in ("double", "triple") :
            out.append(w)
    s, res = out, []
    i = 0
    while i < len(s):  # "double five" -> 55
        if s[i] in ("double", "triple") and i + 1 < len(s) and s[i + 1].isdigit() and len(s[i + 1]) == 1:
            res.append(s[i + 1] * (2 if s[i] == "double" else 3))
            i += 2
        else:
            if s[i].isdigit():
                res.append(s[i])
            i += 1
    return "".join(res)


# ------------------------------------------------------------------------------------------ dates
def _year(n: int) -> int:
    if n < 100:
        return 2000 + n if n <= 30 else 1900 + n
    return n


def parse_date(text: str) -> str | None:
    """'15/8/1990', '15 August 1990', 'August fifteenth nineteen ninety' -> '15/08/1990'."""
    t = to_ascii_digits(text).lower()
    m = re.search(r"\b(\d{1,2})\s*[/\-. ]\s*(\d{1,2})\s*[/\-. ]\s*(\d{2,4})\b", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), _year(int(m.group(3)))
        return f"{d:02d}/{mo:02d}/{y}" if 1 <= d <= 31 and 1 <= mo <= 12 else None
    words = _tokens(t)
    month_idx = next((i for i, w in enumerate(words) if w in MONTHS), None)
    if month_idx is None:
        return None
    month = MONTHS[words[month_idx]]
    before, after = words[:month_idx], words[month_idx + 1:]
    if before:  # "15 August 1990", "fifteenth of August nineteen ninety"
        day_words, year_words = before[-2:], after
    else:  # "August fifteenth nineteen ninety": the day comes right after the month
        k = 2 if len(after) > 1 and after[0] in TENS and (after[1] in ONES or after[1] in ORDINALS) else 1
        day_words, year_words = after[:k], after[k:]
    day = words_to_number(day_words)
    year = _year_from_words(year_words)
    if not day or not (1 <= day <= 31) or not year:
        return None
    return f"{day:02d}/{month:02d}/{year}"


def _year_from_words(ws: list[str]) -> int | None:
    if not ws:
        return None
    if len(ws) == 1 and ws[0].isdigit():
        return _year(int(ws[0]))
    # "nineteen ninety" / "nineteen eighty five": two-part years
    if ws[0] in ONES and 10 <= ONES[ws[0]] <= 20 and len(ws) >= 2 and ws[1] not in SCALES:
        rest = words_to_number(ws[1:3])
        if rest is not None and rest < 100:
            return ONES[ws[0]] * 100 + rest
    n = words_to_number(ws)
    return _year(n) if n else None


# ------------------------------------------------------------------------------------------ yes/no
YES = {"yes", "yeah", "yep", "correct", "right", "ok", "okay", "sure", "haan", "han", "ha", "ji", "sahi", "theek",
       "aamam", "aam", "sari", "avunu", "houdu", "hoy", "ho", "athe", "hya", "hyan",
       "हाँ", "हां", "हा", "जी", "सही", "ठीक", "ஆமாம்", "ஆம்", "சரி", "হ্যাঁ", "হাঁ", "ঠিক", "అవును", "సరే", "ಹೌದು", "ಸರಿ",
       "അതെ", "ശരി", "हो", "होय", "बरोबर", "હા", "બરાબર", "ਹਾਂ", "ਠੀਕ", "ହଁ", "ଠିକ", "ہاں", "جی"}
NO = {"no", "nope", "wrong", "incorrect", "not", "nahi", "nahin", "na", "illai", "illa", "kadu", "ledu", "alla",
      "नहीं", "नही", "ना", "गलत", "ग़लत", "இல்லை", "தவறு", "না", "ভুল", "కాదు", "లేదు", "ಇಲ್ಲ", "ಅಲ್ಲ",
      "അല്ല", "ഇല്ല", "नाही", "ના", "નહીં", "ਨਹੀਂ", "ନା", "نہیں"}


def _words(text: str) -> set[str]:
    """Split on spaces/punctuation only: \\w would cut Indic words at vowel signs (matras, virama)."""
    return {w for w in re.split(r"[\s,.!?।॥:;\"'()]+", text.lower()) if w}


def yes_no(heard: str, client=None) -> bool | None:
    words = _words(heard)
    if words & NO:
        return False
    if words & YES:
        return True
    if client is not None and heard.strip():
        en = _words(client.translate(heard, "en"))
        if en & {"no", "not", "wrong", "incorrect"}:
            return False
        if en & {"yes", "correct", "right", "ok", "okay", "true"}:
            return True
    return None


# ----------------------------------------------------------------------------------------- choices
SYNONYMS = {"female": {"woman", "lady", "girl", "f", "mahila", "stree"}, "male": {"man", "boy", "gents", "m", "purush"},
            "other": {"transgender", "third", "others"}, "new": {"first", "fresh"},
            "follow up": {"followup", "review", "again", "old", "second"}}


def match_option(heard: str, options: list[str], user_lang: str, client=None) -> str | None:
    if not options:
        return None

    def best(candidates: list[str], said: str) -> tuple[str | None, float]:
        said = said.lower().strip(" .")
        scored = []
        for o in candidates:
            ol = o.lower()
            syn = SYNONYMS.get(ol.replace("-", " "), set())
            if said == ol or ol in said.split() or set(said.split()) & syn:
                return o, 1.0
            scored.append((difflib.SequenceMatcher(None, said, ol).ratio(), o))
        score, o = max(scored)
        return o, score

    o, score = best(options, heard)  # same script as the form (e.g. Hindi form, Hindi answer)
    if score >= 0.75 or client is None:
        return o if score >= 0.6 else None
    if user_lang != "en":  # compare in the user's script: 'பென்' (misheard) vs 'பெண்' (Female)
        local = [client.translate(o, user_lang) for o in options]
        o3, score3 = best(local, heard)
        if o3 and score3 >= 0.6:
            return options[local.index(o3)]
    en_said = client.translate(heard, "en")
    en_opts = [o if o.isascii() else client.translate(o, "en") for o in options]
    o2, score2 = best(en_opts, en_said)
    return options[en_opts.index(o2)] if o2 and score2 >= 0.6 else None


# --------------------------------------------------------------------------------------- dispatcher
def looks_garbled(text: str) -> bool:
    """indic-transcribe occasionally returns one character repeated hundreds of times."""
    t = re.sub(r"\s+", "", text)
    if len(t) < 25:
        return False
    return len(set(t)) <= 4 or max(t.count(c) for c in set(t)) > 0.5 * len(t)


def normalise_answer(kind: str, heard: str, user_lang: str, form_lang: str, client=None,
                     options: list[str] | None = None, uppercase: bool = False) -> str:
    """Return the value to write. Empty string means 'could not understand — ask again'."""
    heard = heard.strip().strip("।.")
    if not heard or looks_garbled(heard):
        return ""
    ascii_heard = to_ascii_digits(heard)

    def english() -> str:
        return heard if user_lang == "en" or client is None else client.translate(heard, "en")

    local = None  # number words read from the roman transliteration (Hindi-belt languages, Bengali)

    def numeric_english() -> list[str]:
        nonlocal local
        if local is None:
            local = localised_english(heard, user_lang, client) or ""
        return [t for t in (local, english()) if t]

    if kind in ("phone", "pincode", "sensitive"):
        digits = digit_string(ascii_heard)
        need = {"phone": 10, "pincode": 6}.get(kind, 4)
        for en in (numeric_english() if len(digits) < need else []):
            cand = digit_string(en)
            whole = words_to_number(_tokens(en))  # "six lakh two thousand and one" -> 602001
            if len(cand) < need and whole is not None and len(str(whole)) == need:
                cand = str(whole)
            if len(cand) >= need:
                digits = cand
                break
        if kind == "phone" and len(digits) > 10 and digits.startswith(("91", "0")):
            digits = digits[-10:]
        return digits
    if kind == "number":
        if re.search(r"\d", ascii_heard) and not re.search(r"[^\W\d_]", re.sub(r"\d", "", ascii_heard)):
            return re.sub(r"\D", "", ascii_heard)
        words = _tokens(ascii_heard)
        if all(w.isdigit() for w in words) and words:
            return "".join(words)
        for en in numeric_english():
            n = words_to_number(_tokens(en))
            if n is not None:
                return str(n)
        return re.sub(r"\D", "", ascii_heard)
    if kind == "date":
        return parse_date(ascii_heard) or next((d for d in map(parse_date, numeric_english()) if d), "")
    if kind == "choice":
        return match_option(heard, options or [], user_lang, client) or ""
    if kind == "email":
        e = english().lower()
        e = re.sub(r"\s*(at the rate|at)\s*", "@", e)
        e = re.sub(r"\s*(dot|point)\s*", ".", e)
        return re.sub(r"\s+", "", e)
    return write_text(kind, heard, user_lang, form_lang, client, uppercase=uppercase)


def validate(kind: str, value: str) -> str | None:
    """Return a short problem description, or None if the value looks fine."""
    if kind == "phone" and not re.fullmatch(r"[6-9]\d{9}", value):
        return "A mobile number has 10 digits and starts with 6, 7, 8 or 9."
    if kind == "pincode" and not re.fullmatch(r"[1-9]\d{5}", value):
        return "A PIN code has 6 digits."
    if kind == "date" and not re.fullmatch(r"\d{2}/\d{2}/\d{4}", value):
        return "Please say the day, the month and the year."
    if kind == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", value):
        return "That does not look like an email address."
    if not value:
        return "I could not understand that."
    return None
