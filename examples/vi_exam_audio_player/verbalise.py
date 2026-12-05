"""Stage 3: question text -> text a TTS voice reads correctly, in Hindi ("hi") or English ("en").

    python verbalise.py outputs/Science-SQP_hi/paper.json

Deterministic rules in a fixed order (LaTeX, formulas, numbers + units, years, symbols, Roman numerals,
acronyms, then English words in Hindi via indic-transliterate), so every reading is testable.
Anything left that a voice can't read is announced and logged, never guessed.
"""

import json
import re
import sys
import unicodedata
from collections.abc import Callable
from pathlib import Path

# ---------------------------------------------------------------- number words
HI_0_99 = (
    "शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस "
    "इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस "
    "सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास "
    "इक्यावन बावन तिरेपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ "
    "अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी "
    "बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पंचानवे "
    "छियानवे सत्तानवे अट्ठानवे निन्यानवे"
).split()
EN_0_19 = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
           "fifteen sixteen seventeen eighteen nineteen").split()
EN_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
# Digits inside formulas are said in English in Hindi classrooms too ("एच टू ओ").
HI_EN_DIGITS = ("ज़ीरो वन टू थ्री फ़ोर फ़ाइव सिक्स सेवन एट नाइन टेन इलेवन ट्वेल्व थर्टीन फ़ोर्टीन फ़िफ़्टीन "
                "सिक्सटीन सेवनटीन एटीन नाइनटीन ट्वेंटी").split()
HI_LETTERS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (
    "ए बी सी डी ई एफ़ जी एच आई जे के एल एम एन ओ पी क्यू आर एस टी यू वी डब्ल्यू एक्स वाई ज़ेड").split(), strict=True))


def hi_number(n: int) -> str:
    if n < 100:
        return HI_0_99[n]
    for size, word in ((10**7, "करोड़"), (10**5, "लाख"), (1000, "हज़ार"), (100, "सौ")):
        if n >= size:
            head, rest = divmod(n, size)
            return f"{hi_number(head)} {word}" + (f" {hi_number(rest)}" if rest else "")
    raise AssertionError(n)


def en_number(n: int) -> str:
    if n < 20:
        return EN_0_19[n]
    if n < 100:
        tens, rest = divmod(n, 10)
        return EN_TENS[tens] + (f"-{EN_0_19[rest]}" if rest else "")
    for size, word in ((10**9, "billion"), (10**6, "million"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            head, rest = divmod(n, size)
            return f"{en_number(head)} {word}" + (f" {en_number(rest)}" if rest else "")
    raise AssertionError(n)


def number(text: str, lang: str) -> str:
    """'1500' -> एक हज़ार पाँच सौ; '0.80' -> शून्य दशमलव आठ शून्य (digits after the point one by one)."""
    whole, _, frac = text.replace(",", "").partition(".")
    say = hi_number if lang == "hi" else en_number
    out = say(int(whole or 0))
    if frac:
        out += (" दशमलव " if lang == "hi" else " point ") + " ".join(say(int(d)) for d in frac)
    return out


def year(n: int, lang: str) -> str:
    """1920 -> उन्नीस सौ बीस / nineteen twenty; 2005 -> दो हज़ार पाँच / two thousand five."""
    head, rest = divmod(n, 100)
    if lang == "hi":
        return hi_number(n) if n >= 2000 else f"{hi_number(head)} सौ" + (f" {hi_number(rest)}" if rest else "")
    if 2000 <= n < 2010:
        return en_number(n)
    return f"{en_number(head)} " + ("hundred" if rest == 0 else f"oh {en_number(rest)}" if rest < 10 else en_number(rest))


# ---------------------------------------------------------------- vocabulary
UNITS = {  # unit after a number: (Hindi, English)
    "cm": ("सेंटीमीटर", "centimetre"), "mm": ("मिलीमीटर", "millimetre"), "km": ("किलोमीटर", "kilometre"),
    "m": ("मीटर", "metre"), "mL": ("मिलीलीटर", "millilitre"), "ml": ("मिलीलीटर", "millilitre"),
    "L": ("लीटर", "litre"), "kg": ("किलोग्राम", "kilogram"), "mg": ("मिलीग्राम", "milligram"), "g": ("ग्राम", "gram"),
    "kWh": ("किलोवाट घंटा", "kilowatt hour"), "kW": ("किलोवाट", "kilowatt"), "W": ("वाट", "watt"),
    "V": ("वोल्ट", "volt"), "A": ("एम्पियर", "ampere"), "Ω": ("ओम", "ohm"), "ohm": ("ओम", "ohm"),
    "°C": ("डिग्री सेल्सियस", "degree Celsius"), "Hz": ("हर्ट्ज़", "hertz"), "J": ("जूल", "joule"), "s": ("सेकंड", "second"),
    "%": ("प्रतिशत", "percent"),
}
STATES = {"s": ("ठोस", "solid"), "l": ("द्रव", "liquid"), "g": ("गैस", "gas"), "aq": ("जलीय", "aqueous")}
SYMBOLS = {  # (Hindi, English)
    "+": ("धन", "plus"), "=": ("बराबर", "equals"), "→": ("देता है", "gives"), "⟶": ("देता है", "gives"),
    "△": ("गर्म करने पर देता है", "on heating gives"), "×": ("गुणा", "times"), "∞": ("अनंत", "infinity"),
    "<": ("से कम", "is less than"), ">": ("से अधिक", "is greater than"), "−": ("ऋण", "minus"), "±": ("धन ऋण", "plus or minus"),
    "&": ("और", "and"), "÷": ("भाग", "divided by"),
}
LATEX = {  # command -> replacement text before the other rules run
    r"\longrightarrow": " → ", r"\rightarrow": " → ", r"\to": " → ", r"\infty": " ∞ ", r"\Omega": " Ω ",
    r"\times": " × ", r"\pm": " ± ", r"\degree": "°", r"\circ": "°", r"\%": "%", r"\,": " ", r"\ ": " ",
}
ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}
SPELL = {"NCERT", "DSLR", "UV", "CBSE"}  # said letter by letter
WORDS = {"COVID", "AIDS", "IUPAC"}  # all caps but said as words
ELEMENTS = set("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Fe Cu Zn Ag Au Ba Pb Hg Mn Cr Sn I Br".split())
UNREAD = ("यहाँ एक हिस्सा पढ़ा नहीं जा सका", "a part here could not be read")
LINK = ("वेबसाइट लिंक", "website link")

FORMULA = re.compile(r"(?<![A-Za-z])(\d*|[a-z](?=[A-Z]))((?:[A-Z][a-wz]?\d*|[xy]\d*)+)(\((?:s|l|g|aq)\))?(?![A-Za-z])")
GENOTYPE = re.compile(r"\b([A-Za-z])\1?([A-Za-z])?\2?\b")


def _hi_letters(token: str) -> str:
    return " ".join(HI_LETTERS[c.upper()] for c in token)


def _formula(m: re.Match, lang: str) -> str:
    coeff, body, state = m.group(1), m.group(2), m.group(3)
    parts = re.findall(r"([A-Z][a-wz]?|[xy])(\d*)", body)
    # Only element symbols (or x/y). A formula also needs a digit, a state, x/y, or two parts one of which is a
    # two-letter element (NaOH, ZnO); otherwise "He", "Be" and "NOS" stay words.
    if not all(sym in ELEMENTS or sym in "xy" for sym, _ in parts):
        return m.group(0)
    two_letter = any(len(sym) == 2 for sym, _ in parts) and (len(parts) >= 2 or body not in ("He", "Be"))
    if not (coeff or state or two_letter or any(d for _, d in parts) or any(sym in "xy" for sym, _ in parts)):
        return m.group(0)
    words = []
    if coeff:
        words.append(number(coeff, lang) if coeff.isdigit() else _hi_letters(coeff) if lang == "hi" else coeff)
    for sym, digits in parts:
        words.append(_hi_letters(sym) if lang == "hi" else " ".join(sym.upper()))
        if digits:
            words.append(HI_EN_DIGITS[int(digits)] if lang == "hi" and int(digits) <= 20 else number(digits, lang))
    if state:
        words.append(STATES[state.strip("()")][0 if lang == "hi" else 1])
    return " " + " ".join(words) + " "


def _genotype(token: str, lang: str) -> str:
    """'Bb' -> बड़ा बी छोटा बी / capital B small b: the case carries the meaning."""
    words = []
    for c in token:
        big = c.isupper()
        if lang == "hi":
            words.append(("बड़ा " if big else "छोटा ") + HI_LETTERS[c.upper()])
        else:
            words.append(("capital " if big else "small ") + c)
    return " ".join(words)


def _is_genotype(token: str) -> bool:
    """Allele pairs: Bb, BB, bb, RRyy, rrYY (pairs of one letter, case free)."""
    t = token.lower()
    if len(token) == 2:
        return t[0] == t[1] and token.isalpha()
    return len(token) == 4 and token.isalpha() and t[0] == t[1] and t[2] == t[3] and t[0] != t[2]


# ---------------------------------------------------------------- the rules, in order
def _latex(text: str) -> str:
    text = re.sub(r"\\xrightarrow\{(?:\\text\{)?(heat|ऊष्मा)\}?\}", " △ ", text)
    text = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r" (\1) / (\2) ", text)
    text = re.sub(r"\\(?:text|mathrm|mathbf|operatorname)\{([^{}]*)\}", r"\1", text)
    for cmd, rep in LATEX.items():
        text = text.replace(cmd, rep)
    text = re.sub(r"_\{([^{}]*)\}|_(\w)", lambda m: m.group(1) or m.group(2), text)  # H_2 -> H2 (a formula rule reads it)
    text = re.sub(r"\^\{?2\}?", " ^2 ", text)
    text = re.sub(r"\^\{?3\}?", " ^3 ", text)
    return text.replace("$", " ")


def _powers_and_fractions(text: str, lang: str) -> str:
    text = re.sub(r"\(([^()]+)\) / \(([^()]+)\)", lambda m: f"{m.group(1)} {'बटा' if lang == 'hi' else 'over'} {m.group(2)}", text)
    text = re.sub(r"\b(\d+)/(\d+)\b", lambda m: f"{m.group(1)} {'बटा' if lang == 'hi' else 'over'} {m.group(2)}", text)
    for p, (hi, en) in (("2", ("का वर्ग", "squared")), ("3", ("का घन", "cubed"))):
        text = text.replace(f" ^{p} ", f" {hi if lang == 'hi' else en} ")
    return text


def _units(text: str, lang: str) -> str:
    """Before formulas: "240V" is volts, not vanadium."""
    i = 0 if lang == "hi" else 1
    names = "|".join(sorted(map(re.escape, UNITS), key=len, reverse=True))
    return re.sub(rf"(\d+(?:\.\d+)?)\s?({names})(?![A-Za-z])", lambda m: f" {number(m.group(1), lang)} {UNITS[m.group(2)][i]} ", text)


def _numbers(text: str, lang: str) -> str:
    text = re.sub(r"(?<![\d.])(1[1-9]\d\d|20\d\d|2100)(?![\d.])", lambda m: f" {year(int(m.group(1)), lang)} ", text)
    return re.sub(r"\d+(?:\.\d+)?", lambda m: f" {number(m.group(), lang)} ", text)


def _roman(text: str, lang: str) -> str:
    say = hi_number if lang == "hi" else en_number

    def repl(m):
        return m.group(1) + say(ROMAN[m.group(2).lower()]) + m.group(3)

    text = re.sub(r"(\()([ivxIVX]{1,4})(\))", lambda m: repl(m) if m.group(2).lower() in ROMAN else m.group(0), text)
    text = re.sub(r"(^|\s)([ivxIVX]{1,4})(\.\s)", lambda m: repl(m) if m.group(2).lower() in ROMAN else m.group(0), text)
    # Bare "II", "III", "IV" (statements); bare "ii", "iii" only in Hindi text (English has words like "i.e.").
    # A lone "v" stays a letter: in "v = ∞" it is a variable.
    pattern = r"(?<![A-Za-z])(II|III|IV|VI|VII|VIII)(?![A-Za-z])" if lang == "en" else r"(?<![A-Za-z])(i{1,3}|iv|vi{1,3}|I{2,3}|IV|VI{1,3})(?![A-Za-z])"
    return re.sub(pattern, lambda m: say(ROMAN[m.group(1).lower()]), text)


def _caps_and_letters(text: str, lang: str) -> str:
    def word(m):
        tok = m.group()
        if _is_genotype(tok):
            return _genotype(tok, lang)
        if tok in WORDS:
            return tok if lang == "hi" else tok.lower()  # Hindi: transliterated with the other English words
        if lang == "hi" and (tok.isupper() and len(tok) <= 5 or len(tok) == 1):
            return _hi_letters(tok)  # NCERT, DSLR, a single letter like 'P'
        if lang == "en" and tok in SPELL:
            return " ".join(tok)
        if lang == "en" and tok.isupper() and len(tok) >= 4:
            return tok.lower()  # "GEOGRAPHY" is a word, not letters to spell
        return tok

    return re.sub(r"[A-Za-z]+", word, text)


def _symbols(text: str, lang: str) -> str:
    i = 0 if lang == "hi" else 1
    for sym, words in SYMBOLS.items():
        text = text.replace(sym, f" {words[i]} ")
    text = re.sub(r"_{3,}|\.{4,}", " रिक्त स्थान " if lang == "hi" else " blank ", text)
    return text.replace(" | ", ", ").replace("*", " ")


def _devanagari_only(text: str) -> bool:
    return all(not c.isalpha() or "\u0900" <= c <= "\u097f" for c in text)


def _english_in_hindi(text: str, transliterate: Callable[[str], str], problems: list[str]) -> str:
    """Runs of English words go one phrase per call. The model sometimes answers in another script
    ("Power Sharing" -> Bengali), so results are checked: retry word by word, else keep the English and log it."""

    def one(phrase: str) -> str:
        said = LEXICON.get(phrase) or transliterate(phrase)
        if _devanagari_only(said):
            return said
        words = [LEXICON.get(w) or transliterate(w) for w in phrase.split()] if " " in phrase else []
        if words and all(map(_devanagari_only, words)):
            return " ".join(words)
        problems.append(f"no Devanagari transliteration for {phrase!r}")
        return phrase

    return re.sub(r"[A-Za-z]+(?:'[A-Za-z]+)?(?:\s+[A-Za-z]+(?:'[A-Za-z]+)?)*", lambda m: one(m.group()), text)


def speakable(text: str, lang: str, transliterate: Callable[[str], str] | None = None) -> tuple[str, list[str]]:
    """Return (text to speak, fragments that could not be read). lang is "hi" or "en"."""
    i = 0 if lang == "hi" else 1
    text = text.replace("²", " ^2 ").replace("³", " ^3 ")
    text = unicodedata.normalize("NFKC", text)  # maths italic 𝑓 -> f
    text = re.sub(r"(?:https?://)?\S+\.(?:com|in|org|gov|nic)\S*", f" {LINK[i]} ", text)
    # "8.1. Explain…" is part 1 of question 8, not "eight point one".
    text = re.sub(r"^\s*\d{1,2}\.(\d)\.\s+", lambda m: f"{'भाग' if lang == 'hi' else 'Part'} {m.group(1)}. ", text)
    # "1-iii, 2-ii" (match the columns): a Roman numeral after "digit-" is a column label, not a genotype "ii".
    text = re.sub(r"(\d)\s*[-–]\s*([ivx]{1,4})(?![A-Za-z])",
                  lambda m: f"{m.group(1)} {('के साथ', 'with')[i]} {ROMAN[m.group(2)]}" if m.group(2) in ROMAN else m.group(0),
                  text)
    text = _latex(text)
    # LaTeX commands the rules don't know (\sqrt{2}, \int…) are announced, with their arguments, as one unreadable part.
    unknown = re.findall(r"\\[A-Za-z]+(?:\{[^{}]*\})*", text)
    text = re.sub(r"\\[A-Za-z]+(?:\{[^{}]*\})*", f" {UNREAD[i]} ", text)
    text = _units(text, lang)
    text = re.sub(r"(?<=\w)\s+X\s+(?=\w)", " क्रॉस " if lang == "hi" else " cross ", text)  # "BB X bb", before formulas add letters
    text = FORMULA.sub(lambda m: _formula(m, lang), text)
    text = _powers_and_fractions(text, lang)
    text = _numbers(text, lang)
    text = _symbols(text, lang)
    text = _roman(text, lang)
    text = _caps_and_letters(text, lang)
    untransliterated: list[str] = []
    if lang == "hi":
        text = _english_in_hindi(text, transliterate or default_transliterate, untransliterated)

    unhandled = re.findall(r"\S*[\\{}^_$]\S*", text)
    if unhandled:
        text = re.sub(r"\S*[\\{}^_$]\S*", f" {UNREAD[i]} ", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.?)])", r"\1", re.sub(r"\(\s+", "(", text))
    return text.strip(), unknown + unhandled + untransliterated


# ---------------------------------------------------------------- transliteration (Hindi papers only)
TRANSLIT_CACHE = Path(__file__).parent / "outputs" / "cache" / "transliterate.json"
# Pinned readings, never sent to the API. "Power Sharing" (an NCERT chapter title) came back as Bengali, and
# "Power" alone as Punjabi, so it is pinned.
LEXICON = {"Source": "स्रोत", "Translated": "अनुवादित", "Adapted from": "से रूपांतरित", "mL": "मिलीलीटर", "pH": "पी एच",
           "Power Sharing": "पावर शेयरिंग"}


def default_transliterate(phrase: str) -> str:
    """English phrase -> Devanagari via indic-transliterate, cached. Sends the phrase alone, never a whole
    sentence, because the model sometimes translates instead ("photosynthesis" -> "प्रकाश संश्लेषण")."""
    cache = json.loads(TRANSLIT_CACHE.read_text(encoding="utf-8")) if TRANSLIT_CACHE.exists() else {}
    if phrase not in cache:
        import bodhan

        resp = bodhan.post("TRANSLITERATE", "/v1/chat/completions",
                           json={"model": "indic-transliterate", "messages": [{"role": "user", "content": phrase}]})
        cache[phrase] = resp.json()["choices"][0]["message"]["content"].strip()
        TRANSLIT_CACHE.parent.mkdir(parents=True, exist_ok=True)
        TRANSLIT_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    return cache[phrase]


def build(paper_dir: Path) -> dict:
    """paper.json -> speakable.json in the same folder; returns its contents."""
    paper = json.loads((paper_dir / "paper.json").read_text(encoding="utf-8"))
    lang = paper["lang"]
    out, problems = [], []
    for s in paper["sections"]:
        for q in s["questions"]:
            spoken = {"number": q["number"], "lines": [], "vi_lines": []}
            for key in ("lines", "vi_lines"):
                for line in q[key]:
                    said, unhandled = speakable(line, lang)
                    spoken[key].append(said)
                    problems += [f"Q{q['number']}: could not read {u!r}" for u in unhandled]
            out.append(spoken)
    result = {"lang": lang, "questions": out, "problems": problems}
    (paper_dir / "speakable.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return result


if __name__ == "__main__":
    paper_dir = Path(sys.argv[1]).parent
    result = build(paper_dir)
    lines = sum(len(q["lines"]) + len(q["vi_lines"]) for q in result["questions"])
    print(f"{paper_dir.name}: {lines} lines, {len(result['problems'])} unreadable fragments")
    for p in result["problems"]:
        print("  !!", p)
    print(f"-> {paper_dir / 'speakable.json'}")
