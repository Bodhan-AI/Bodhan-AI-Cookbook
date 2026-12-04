import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class LangInfo:
    code: str
    script: str
    ranges: list[tuple[int, int]]
    digits_start: int
    sentence_ends: tuple[str, ...]
    default_voice: str
    asr_code: str
    rtl: bool
    # Other scripts the language is legitimately written in (e.g. Kashmiri in Devanagari).
    alt_scripts: tuple[str, ...] = ()

    @property
    def scripts(self) -> frozenset[str]:
        return frozenset({self.script, *self.alt_scripts})


_DEVA = [(0x0900, 0x097F)]
_ARAB = [(0x0600, 0x06FF), (0x0750, 0x077F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)]
_DANDA = ("\u0964", ".")
_URDU_ENDS = ("\u06d4", "\u061f", "\u060c")

# Every language the Bodhan API lists for Indic-Translate or Indic-Speak (scripts/bodhan_api_rules.json).
# A language missing from this table is not an error: see ``get_lang`` callers, which abstain.
_LANGUAGE_TABLE: dict[str, LangInfo] = {
    "en": LangInfo("en", "Latin", [(0x0000, 0x052F)], 0, (".", "!", "?"), "en-US", "en", False),
    "hi": LangInfo("hi", "Devanagari", _DEVA, 0x0966, _DANDA, "Kavya", "hi", False),
    "bn": LangInfo("bn", "Bengali", [(0x0980, 0x09FF)], 0x09E6, _DANDA, "Ishita", "bn", False),
    "mr": LangInfo("mr", "Devanagari", _DEVA, 0x0966, _DANDA, "Anagha", "mr", False),
    "te": LangInfo("te", "Telugu", [(0x0C00, 0x0C7F)], 0x0C66, (".",), "Sravani", "te", False),
    "ta": LangInfo("ta", "Tamil", [(0x0B80, 0x0BFF)], 0x0BE6, (".",), "Anitha", "ta", False),
    "gu": LangInfo("gu", "Gujarati", [(0x0A80, 0x0AFF)], 0x0AE6, _DANDA, "Dhara", "gu", False),
    "kn": LangInfo("kn", "Kannada", [(0x0C80, 0x0CFF)], 0x0CE6, (".",), "Deepika", "kn", False),
    "ml": LangInfo("ml", "Malayalam", [(0x0D00, 0x0D7F)], 0x0D66, (".",), "Lakshmi", "ml", False),
    "or": LangInfo("or", "Odia", [(0x0B00, 0x0B7F)], 0x0B66, _DANDA, "Itishree", "or", False),
    "pa": LangInfo("pa", "Gurmukhi", [(0x0A00, 0x0A7F)], 0x0A66, _DANDA, "Kaur", "pa", False),
    "as": LangInfo("as", "Bengali", [(0x0980, 0x09FF)], 0x09E6, _DANDA, "Prastuti", "as", False),
    "ur": LangInfo("ur", "Arabic", _ARAB, 0x0660, _URDU_ENDS, "Saba", "ur", True),
    "ne": LangInfo("ne", "Devanagari", _DEVA, 0x0966, _DANDA, "Srijana", "ne", False),
    "kok": LangInfo("kok", "Devanagari", _DEVA, 0x0966, _DANDA, "Anjali", "kok", False),
    "mai": LangInfo("mai", "Devanagari", _DEVA, 0x0966, _DANDA, "Vaidehi", "mai", False),
    "sa": LangInfo("sa", "Devanagari", _DEVA, 0x0966, _DANDA, "Bharati", "sa", False),
    "doi": LangInfo("doi", "Devanagari", _DEVA, 0x0966, _DANDA, "Preeti", "doi", False),
    "brx": LangInfo("brx", "Devanagari", _DEVA, 0x0966, _DANDA, "Gwrbw", "brx", False),
    "ks": LangInfo("ks", "Arabic", _ARAB, 0x06F0, _URDU_ENDS, "Zoon", "ks", True, ("Devanagari",)),
    "sd": LangInfo("sd", "Arabic", _ARAB, 0x06F0, _URDU_ENDS, "Moomal", "sd", True, ("Devanagari",)),
    "mni": LangInfo(
        "mni", "Meitei Mayek", [(0xAAE0, 0xAAFF), (0xABC0, 0xABFF)], 0xABF0,
        ("\uabeb", "."), "Thoibi", "mni", False, ("Bengali",),
    ),
    "sat": LangInfo(
        "sat", "Ol Chiki", [(0x1C50, 0x1C7F)], 0x1C50, ("\u1c7e", "\u1c7f", "."), "Phulmani", "sat", False,
    ),
}

HF_DATASET_LANGUAGE_CODES = {
    "hi": "hin_Deva",
    "bn": "ben_Beng",
    "mr": "mar_Deva",
    "te": "tel_Telu",
    "ta": "tam_Taml",
    "gu": "guj_Gujr",
    "kn": "kan_Knda",
    "ml": "mal_Mlym",
    "or": "ory_Orya",
    "pa": "pan_Guru",
    "as": "asm_Beng",
    "ur": "urd_Arab",
}


def get_lang(code: str) -> LangInfo | None:
    return _LANGUAGE_TABLE.get(code)


def dominant_script(text: str) -> str:
    counts: dict[str, int] = {}
    for char in text:
        if char.isalpha():
            name = unicodedata.name(char, "")
            if "DEVANAGARI" in name:
                script = "Devanagari"
            elif "BENGALI" in name:
                script = "Bengali"
            elif "TAMIL" in name:
                script = "Tamil"
            elif "TELUGU" in name:
                script = "Telugu"
            elif "KANNADA" in name:
                script = "Kannada"
            elif "MALAYALAM" in name:
                script = "Malayalam"
            elif "GUJARATI" in name:
                script = "Gujarati"
            elif "GURMUKHI" in name:
                script = "Gurmukhi"
            elif "ORIYA" in name:
                script = "Odia"
            elif "ARABIC" in name:
                script = "Arabic"
            elif "MEETEI MAYEK" in name:
                script = "Meitei Mayek"
            elif "OL CHIKI" in name:
                script = "Ol Chiki"
            elif ord(char) < 128:
                script = "Latin"
            else:
                script = "Other"
            counts[script] = counts.get(script, 0) + 1
    if not counts:
        return "Unknown"
    return max(counts, key=lambda script: (counts[script], script))
