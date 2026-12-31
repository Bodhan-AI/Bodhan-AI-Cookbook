"""Settings, language tables and paths. Everything secret comes from the environment."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

RECIPE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(RECIPE_DIR / ".env")

BASE_URL = os.environ.get("BODHAN_BASE_URL", "https://api.bodhan.ai").rstrip("/")
TIMEOUT = 120
OUTPUTS = RECIPE_DIR / "outputs"
CACHE = OUTPUTS / "cache"
SAMPLE_DATA = RECIPE_DIR / "sample_data"

MODELS = {
    "ocr": "indic-ocr",
    "translate": "indic-translate",
    "transliterate": "indic-transliterate",
    "speak": "indic-speak",
    "transcribe": "indic-transcribe",
}


class ConfigError(RuntimeError):
    pass


def api_key(capability: str) -> str:
    """One key for everything (BODHAN_API_KEY), or a per-model key such as BODHAN_OCR_API_KEY."""
    key = os.environ.get(f"BODHAN_{capability.upper()}_API_KEY") or os.environ.get("BODHAN_API_KEY")
    if not key:
        raise ConfigError(
            f"No API key for {MODELS[capability]}. Set BODHAN_API_KEY (or BODHAN_{capability.upper()}_API_KEY) "
            "in .env — get one at https://console.bodhan.ai"
        )
    return key


# Languages a person can *speak* to the app: supported by indic-transcribe, indic-translate and indic-speak.
LANGUAGES = {
    "as": "Assamese", "bn": "Bengali", "brx": "Bodo", "doi": "Dogri", "en": "English", "gu": "Gujarati",
    "hi": "Hindi", "kn": "Kannada", "kok": "Konkani", "ks": "Kashmiri", "mai": "Maithili", "ml": "Malayalam",
    "mni": "Manipuri", "mr": "Marathi", "ne": "Nepali", "or": "Odia", "pa": "Punjabi", "sa": "Sanskrit",
    "sat": "Santali", "sd": "Sindhi", "ta": "Tamil", "te": "Telugu", "ur": "Urdu",
}

# indic-speak voices (scripts/bodhan_api_rules.json). English uses an Indian-English voice.
VOICES = {
    "as": ["Prastuti", "Ankur"], "bn": ["Ishita", "Sourav"], "brx": ["Gwrbw", "Sansuma"], "doi": ["Preeti", "Sham"],
    "en": ["Kavya", "Amit"], "gu": ["Dhara", "Parth"], "hi": ["Kavya", "Suhani", "Amit"], "kn": ["Deepika", "Adarsh"],
    "kok": ["Anjali", "Sandeep"], "ks": ["Zoon", "Ishfaq"], "mai": ["Vaidehi", "Madhukar"], "ml": ["Lakshmi", "Kiran"],
    "mni": ["Thoibi", "Chaoba"], "mr": ["Anagha", "Chinmay"], "ne": ["Srijana", "Sagar"], "or": ["Itishree", "Akash"],
    "pa": ["Kaur", "Manpreet"], "sa": ["Bharati", "Aryaman"], "sat": ["Phulmani", "Sibu"], "sd": ["Moomal", "Rano"],
    "ta": ["Anitha", "Arun"], "te": ["Sravani", "Vamsi"], "ur": ["Saba", "Zaid"],
}
SPEAK_STYLE = "Customer Care"

# Script names used when asking indic-transliterate for native output on the chat route.
SCRIPT_NAMES = {
    "as": "Assamese (Bengali-Assamese script)", "bn": "Bengali", "brx": "Bodo (Devanagari)", "doi": "Dogri (Devanagari)",
    "gu": "Gujarati", "hi": "Hindi (Devanagari)", "kn": "Kannada", "kok": "Konkani (Devanagari)",
    "ks": "Kashmiri (Perso-Arabic)", "mai": "Maithili (Devanagari)", "ml": "Malayalam", "mni": "Manipuri (Meitei Mayek)",
    "mr": "Marathi (Devanagari)", "ne": "Nepali (Devanagari)", "or": "Odia", "pa": "Punjabi (Gurmukhi)",
    "sa": "Sanskrit (Devanagari)", "sat": "Santali (Ol Chiki)", "sd": "Sindhi (Devanagari)", "ta": "Tamil",
    "te": "Telugu", "ur": "Urdu (Perso-Arabic)",
}

# Unicode block of each script, used to guess the form's language from OCR text.
SCRIPT_RANGES = [
    ("hi", 0x0900, 0x097F), ("bn", 0x0980, 0x09FF), ("pa", 0x0A00, 0x0A7F), ("gu", 0x0A80, 0x0AFF),
    ("or", 0x0B00, 0x0B7F), ("ta", 0x0B80, 0x0BFF), ("te", 0x0C00, 0x0C7F), ("kn", 0x0C80, 0x0CFF),
    ("ml", 0x0D00, 0x0D7F), ("ur", 0x0600, 0x06FF),
]

MAX_RECORD_SECONDS = 25  # indic-transcribe takes about 30 s per request
