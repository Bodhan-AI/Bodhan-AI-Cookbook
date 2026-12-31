"""Offline voice commands for the player: the command table, the matcher, and the recogniser download.

    python voice.py fetch      # vosk-browser + small Hindi and Indian-English models -> outputs/voice/ (about 85 MB)

The student holds C and speaks. Vosk (https://alphacephei.com/vosk, Apache-2.0) runs in the browser, offline,
and may only answer with one of the phrases below (a grammar), which keeps a small model accurate and stops
ordinary speech from triggering anything. Each phrase maps to the keys it stands for, so voice and keyboard
share one code path in player/template.html.
"""

import hashlib
import io
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

import requests
from verbalise import en_number, hi_number

VOICE_DIR = Path(__file__).parent / "outputs" / "voice"
MAX_QUESTION = 60
VOSK_JS = ("https://registry.npmjs.org/vosk-browser/-/vosk-browser-0.0.8.tgz",
           "fd16fc7e64c935d7a79cf07c8f67d84232b6485376a59144af8a234979a9a4b4")
MODEL = {"hi": "vosk-model-small-hi-0.22", "en": "vosk-model-small-en-in-0.4"}
MODEL_URL = "https://alphacephei.com/vosk/models/{}.zip"

_KEYS = {
    "next": ["n"], "previous": ["p"], "repeat": ["r"], "sentence": ["s"], "play": [" "], "pause": [],
    "options": ["o"], "marks": ["m"], "time": ["t"], "slower": ["1"], "normal": ["2"], "faster": ["3"], "help": ["h"],
    "flag": ["f"], "flagged": ["l"], "done": ["d"], "left": ["w"],
}
_SAID = {
    "hi": {"next": ["अगला प्रश्न", "अगला"], "previous": ["पिछला प्रश्न", "पिछला"], "repeat": ["दोबारा", "फिर से"],
           "sentence": ["वाक्य दोबारा"], "play": ["चलाओ"], "pause": ["रुको"], "options": ["विकल्प"], "marks": ["अंक"],
           "time": ["समय", "कितना समय बचा है"], "slower": ["धीरे"], "normal": ["सामान्य गति"], "faster": ["तेज"],
           "help": ["मदद"], "flag": ["चिह्नित करो"], "flagged": ["चिह्नित प्रश्न"], "done": ["हो गया"],
           "left": ["कौन से बाकी हैं"]},
    "en": {"next": ["next question", "next"], "previous": ["previous question", "previous", "back"],
           "repeat": ["repeat", "again"], "sentence": ["repeat sentence"], "play": ["play"], "pause": ["pause", "stop"],
           "options": ["options"], "marks": ["marks"], "time": ["time", "time left"], "slower": ["slower"],
           "normal": ["normal speed"], "faster": ["faster"], "help": ["help"], "flag": ["flag"],
           "flagged": ["flagged questions"], "done": ["done"], "left": ["which are left"]},
}
_OPTION = {"hi": ("विकल्प", "कखगघ"), "en": ("option", "abcd")}


def commands(lang: str, questions: int = MAX_QUESTION) -> dict[str, list[str]]:
    """Spoken phrase -> keys, for one language. "question N" only up to the paper's last question: fewer numbers,
    fewer look-alikes (तीन/तीस, सात/साठ)."""
    out = {said: _KEYS[name] for name, phrases in _SAID[lang].items() for said in phrases}
    word, letters = _OPTION[lang]
    out |= {f"{word} {letter}": ["o", key] for letter, key in zip(letters, "abcd", strict=True)}
    for n in range(1, questions + 1):
        said = hi_number(n) if lang == "hi" else en_number(n).replace("-", " ")
        out[f"{'प्रश्न' if lang == 'hi' else 'question'} {said}"] = ["g", *str(n), "Enter"]
    return out


def match(text: str, table: dict[str, list[str]]) -> list[str] | None:
    """Recogniser text -> keys, or None. Same rule as `command()` in player/template.html.

    One unknown word is forgiven ("[unk] next question": a breath or a cough first), more is ordinary speech;
    a word heard twice in a row counts once ("विकल्प विकल्प")."""
    words = text.split()
    if words.count("[unk]") > 1:
        return None
    said = " ".join(w for i, w in enumerate(words) if w != "[unk]" and (i == 0 or w != words[i - 1]))
    return table.get(said)


def _download(url: str) -> bytes:
    resp = requests.get(url, timeout=300)
    resp.raise_for_status()
    return resp.content


def fetch() -> None:
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    js = VOICE_DIR / "vosk.js"
    if not js.exists():
        url, sha = VOSK_JS
        tgz = _download(url)
        if hashlib.sha256(tgz).hexdigest() != sha:
            sys.exit(f"vosk-browser download does not match its pinned checksum: {url}")
        with tarfile.open(fileobj=io.BytesIO(tgz)) as t:
            js.write_bytes(t.extractfile("package/dist/vosk.js").read())  # type: ignore[union-attr]
    for name in MODEL.values():
        dest = VOICE_DIR / f"{name}.tar.gz"
        if dest.exists():
            continue
        print(f"downloading {name} …")
        # vosk-browser loads .tar.gz and the models ship as .zip. Unzip, then tar the folder: vosk-browser hangs on
        # an archive without directory entries.
        with tempfile.TemporaryDirectory() as tmp, tarfile.open(dest, "w:gz") as t:
            zipfile.ZipFile(io.BytesIO(_download(MODEL_URL.format(name)))).extractall(tmp)
            t.add(Path(tmp) / name, arcname=name)
    print(f"-> {VOICE_DIR}")


if __name__ == "__main__":
    if sys.argv[1:] != ["fetch"]:
        sys.exit(__doc__)
    fetch()
