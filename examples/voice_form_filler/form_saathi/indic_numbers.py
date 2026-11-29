"""Read spoken Hindi / Bengali number words from their roman transliteration.

Why: indic-translate is unreliable on number words (it turned 'पचासी हज़ार' = 85,000 into "fifty
thousand" and 'दो मार्च' into "on march"), while indic-transliterate renders them faithfully
('Pachasi hajar', 'Do march'). So for these languages we transliterate and look the words up here,
with fuzzy matching for spelling variants (hazar / hajar, pachasi / pachashi).
"""
from __future__ import annotations

import difflib
import re

HINDI = """
0 shunya sunya zero|1 ek|2 do|3 teen tin|4 char chaar|5 paanch panch|6 chhah chhe chah chhai|7 saat sat|8 aath aat
9 nau no|10 das dus|11 gyarah gyara|12 barah bara|13 terah tera|14 chaudah chauda|15 pandrah pandra|16 solah sola
17 satrah satra|18 atharah athara|19 unnis unees unnees|20 bees bis|21 ikkis|22 bais|23 teis|24 chaubis|25 pachchis pachis
26 chhabbis|27 sattais|28 atthais|29 untis|30 tees tis|31 ikattis|32 battis|33 taintis|34 chauntis|35 paintis|36 chhattis
37 saintis|38 adtis artis|39 untalis|40 chalis chalees|41 iktalis|42 bayalis|43 taintalis|44 chavalis|45 paintalis
46 chhiyalis|47 saintalis|48 adtalis artalis|49 unchas|50 pachas pachaas|51 ikyavan|52 bavan|53 tirpan|54 chauvan
55 pachpan|56 chhappan|57 sattavan|58 atthavan|59 unsath|60 saath|61 iksath|62 basath baasath|63 tirsath|64 chausath
65 painsath|66 chhiyasath|67 sadsath|68 adsath arsath|69 unhattar|70 sattar|71 ikhattar|72 bahattar|73 tihattar
74 chauhattar|75 pachhattar|76 chhihattar|77 sathattar|78 athhattar|79 unasi unnasi|80 assi asi|81 ikyasi|82 bayasi
83 tirasi|84 chaurasi|85 pachasi|86 chhiyasi|87 sattasi|88 athasi|89 navasi nawasi|90 nabbe nabbe|91 ikyanve
92 banve|93 tiranve|94 chauranve|95 pachanve|96 chhiyanve|97 sattanve|98 atthanve|99 ninyanve
"""
BENGALI = """
1 ek|2 dui|3 tin|4 char|5 panch|6 chhoy choy|7 saat|8 aat|9 noy|10 dosh|11 egaro|12 baro|13 tero|14 choddo|15 ponero
16 sholo|17 sotero|18 athero|19 unish|20 kuri|25 pochish|30 tirish|40 chollish|50 ponchash|60 shat|70 sottor|80 ashi
85 pochashi pachashi|90 nobboi
"""
SCALES = {"sau": "hundred", "so": "hundred", "sho": "hundred", "hazaar": "thousand", "hazar": "thousand",
          "hajar": "thousand", "hajaar": "thousand", "lakh": "lakh", "laakh": "lakh", "lac": "lakh", "lokkho": "lakh",
          "laikh": "lakh", "crore": "crore", "karod": "crore", "karor": "crore", "koti": "crore"}
ORDINAL_SUFFIX = re.compile(r"(vin|vi|ven|wan|wa|tha|thi|ra|ri|om|tom)$")  # dasvin, dasvi, choutha, doshom

LANGS = {"hi", "mr", "mai", "bho", "doi", "ne", "pa", "gu", "bn", "as", "ur", "kok", "brx", "sa"}


def _table(spec: str) -> dict[str, int]:
    out = {}
    for entry in spec.replace("\n", "|").split("|"):
        parts = entry.split()
        if parts:
            for word in parts[1:]:
                out[word] = int(parts[0])
    return out


WORDS = {**_table(HINDI), **_table(BENGALI)}
_VOCAB = list(WORDS) + list(SCALES)
# English words that survive transliteration as-is; never fuzzy-match them ("march" is not "char").
KEEP = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
        "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "hundred", "thousand",
        "double", "triple", "zero", "and"}


def _lookup(token: str) -> str | None:
    t = token.lower()
    if t in KEEP or t.isdigit():
        return None
    if t in SCALES:
        return SCALES[t]
    if t in WORDS:
        return str(WORDS[t])
    if len(t) >= 4:
        close = difflib.get_close_matches(t, _VOCAB, n=1, cutoff=0.82)
        if not close:
            stem = ORDINAL_SUFFIX.sub("", t)  # "dasvin" -> "das" (10th)
            close = [stem] if stem in WORDS else []
        if close:
            c = close[0]
            return SCALES.get(c) or str(WORDS[c])
    return None


FILLER = {"and", "aur", "ka", "ki", "ke", "tarikh", "taarikh", "saal", "san", "sal", "rupaye", "rupees", "rs"}


def roman_numbers_to_english(roman: str, strict: bool = False) -> str | None:
    """'Pachasi hajar' -> '85 thousand'; 'Do march do hazar nau' -> '2 march 2 thousand 9'.

    strict=True returns None when any word is not a number word, month or filler, so that English
    number words spelled in Indic script ('सिक्स लैख' -> 'siks laikh') fall through to translation.
    """
    out = []
    for tok in re.split(r"[\s,.;]+", roman.strip()):
        if not tok:
            continue
        hit = _lookup(tok)
        if hit is None and strict and not (tok.lower() in KEEP or tok.isdigit() or tok.lower() in FILLER):
            return None
        out.append(hit or tok.lower())
    return " ".join(out)


def localised_english(heard: str, user_lang: str, client) -> str | None:
    """Number words in the user's language -> an English-like string the English parsers understand."""
    if client is None or user_lang not in LANGS or heard.isascii():
        return None
    return roman_numbers_to_english(client.transliterate(heard, user_lang, "roman"), strict=True)
