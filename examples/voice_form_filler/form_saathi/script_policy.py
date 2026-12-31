"""Translate or transliterate? The rule that decides how a spoken answer is written on the form.

| field kind              | form language = user's language | form in English                | form in another Indic language        |
|-------------------------|---------------------------------|--------------------------------|---------------------------------------|
| proper_noun (names)     | as spoken                       | transliterate -> roman         | transliterate -> roman -> form script |
| address (3+ words)      | as spoken                       | translate (keeps place names,  | translate                              |
|                         |                                 | turns 'தெரு' into 'Street')     |                                        |
| address (1-2 words)     | as spoken                       | transliterate (a place name)   | transliterate                          |
| description / text      | as spoken                       | translate                      | translate                              |
Numbers, dates, phones and choices are handled in normalize.py before this table applies.
"""
from __future__ import annotations

import re

SMALL_NUMBERS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
                 "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
                 "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17", "eighteen": "18",
                 "nineteen": "19", "twenty": "20"}


def write_text(kind: str, heard: str, user_lang: str, form_lang: str, client=None, uppercase: bool = False) -> str:
    text = heard.strip().strip("।.")
    if user_lang != form_lang and client is not None:
        # One- or two-word addresses are place names ("Kottur"): translating them invents meanings.
        if kind == "proper_noun" or (kind == "address" and len(text.split()) <= 2):
            roman = text if user_lang == "en" else client.transliterate(text, user_lang, "roman")
            text = roman if form_lang == "en" else client.transliterate(roman, form_lang, "native")
        else:
            text = client.translate(text, form_lang)
    text = re.sub(r"\s+", " ", text).strip().strip("।.")
    if form_lang == "en":
        if uppercase:
            return text.upper()
        if kind == "address":  # "twelve gandhi street" -> "12 Gandhi Street"
            words = [SMALL_NUMBERS.get(w.lower(), w) for w in text.split()]
            return " ".join(w if w[:1].isdigit() or w.isupper() else w[:1].upper() + w[1:] for w in words)
        if kind == "proper_noun":
            return " ".join(w[:1].upper() + w[1:] for w in text.split())
        if kind in ("description", "text") and text:
            return text[0].upper() + text[1:]
    return text
