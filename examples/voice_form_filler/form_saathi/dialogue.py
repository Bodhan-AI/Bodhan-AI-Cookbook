"""The interview: ask each field aloud, listen, write it down, read it back, confirm.

Per field:  ASK -> LISTEN -> UNDERSTAND -> CONFIRM --yes--> next
                                           \\--no--> ask again (twice), then the helper types it or skips.
Questions are written in English from the field's kind and label, then translated with indic-translate,
so every one of the 22 languages works without hand-written prompts.
"""
from __future__ import annotations

import contextlib
import io
import re
import wave
from dataclasses import dataclass, field

from .bodhan_client import BodhanClient
from .models import Field, FormSchema
from .normalize import normalise_answer, validate, yes_no

GLOSSARY = {  # one-line explanations of form jargon, spoken before the question
    "nominee": "A nominee is the person who receives the money if something happens to you.",
    "occupation": "Occupation means the work you do.",
    "pin": "The PIN code is the six-digit postal code of your area.",
    "relationship": "Say how this person is related to you, for example son, wife or brother.",
    "guardian": "A guardian is the adult responsible for the student.",
    "income": "Say the total money your family earns in one year.",
    "complaint": "Tell me the main health problem you came for today.",
}
MAX_ATTEMPTS = 3


def _label(f: Field) -> str:
    text = re.sub(r"^\s*\d+[.)]\s*", "", f.label_en or f.label)
    return re.sub(r"\s*\(.*?\)", "", text).strip(" :")  # "(in CAPITALS)", "(DD/MM/YYYY)" are for the eye


def question_en(f: Field) -> str:
    label = _label(f).lower()
    if f.kind == "choice":
        opts = [o.text for o in f.options]
        listed = ", ".join(opts[:-1]) + f" or {opts[-1]}" if len(opts) > 1 else opts[0]
        return f"{_label(f)}: is it {listed}?"
    templates = {
        "date": f"Please tell me the {label}. Say the day, the month and the year.",
        "phone": f"Please say the {label}, one digit at a time.",
        "pincode": "Please say the six-digit PIN code, one digit at a time.",
        "number": f"Please tell me the {label}.",
        "address": f"Please tell me the {label}: house number, street, and village or town.",
        "email": "Please say the email address.",
    }
    return templates.get(f.kind, f"Please tell me the {label}.")


def explanation_en(f: Field) -> str | None:
    low = (f.label_en or f.label).lower()
    return next((text for key, text in GLOSSARY.items() if key in low), None)


@dataclass
class Answer:
    field_id: str
    heard: str = ""          # what indic-transcribe returned, in the user's language
    value: str = ""          # what will be written on the form
    status: str = "pending"  # pending | heard | confirmed | typed | skipped
    attempts: int = 0
    problem: str | None = None


@dataclass
class Interview:
    schema: FormSchema
    user_lang: str
    voice: str
    client: BodhanClient
    answers: dict[str, Answer] = field(default_factory=dict)
    index: int = 0

    def __post_init__(self) -> None:
        # Questions are the same for everyone and are cached; answers are personal and never touch the disk.
        self.private = self.client.ephemeral()
        self.queue = [f for f in self.schema.fields if f.fillable and f.kind != "sensitive"]
        for f in self.queue:
            self.answers.setdefault(f.id, Answer(f.id))

    # ------------------------------------------------------------------ navigation
    @property
    def current(self) -> Field | None:
        return self.queue[self.index] if self.index < len(self.queue) else None

    @property
    def done(self) -> bool:
        return self.index >= len(self.queue)

    def next(self) -> None:
        self.index += 1

    def go_to(self, field_id: str) -> None:
        self.index = next((i for i, f in enumerate(self.queue) if f.id == field_id), self.index)

    # ------------------------------------------------------------------ language
    def say(self, english: str, private: bool = False) -> str:
        """English sentence -> the user's language."""
        if self.user_lang == "en":
            return english
        return (self.private if private else self.client).translate(english, self.user_lang)

    def audio(self, text: str, private: bool = False) -> bytes:
        """Speech in the chosen voice. private=True for anything that contains an answer."""
        return (self.private if private else self.client).speak(text, self.voice, self.user_lang)

    def question(self, f: Field) -> tuple[str, str]:
        """(question in the user's language, the same in English for the helper)."""
        parts = [p for p in (explanation_en(f), question_en(f)) if p]
        english = " ".join(parts)
        return " ".join(self.say(p) for p in parts), english

    # ------------------------------------------------------------------ answering
    def hear(self, f: Field, wav: bytes) -> Answer:
        a = self.answers[f.id]
        a.attempts += 1
        a.heard = self.private.transcribe(trim_wav(wav), self.user_lang)
        a.value = normalise_answer(f.kind, a.heard, self.user_lang, self.schema.form_language, self.private,
                                   options=[o.text for o in f.options], uppercase=f.uppercase)
        a.problem = validate(f.kind, a.value)
        a.status = "heard"
        return a

    def type_in(self, f: Field, value: str) -> None:
        a = self.answers[f.id]
        a.value, a.status, a.problem = value.strip(), "typed", None

    def skip(self, f: Field) -> None:
        self.answers[f.id].status = "skipped"

    def confirm(self, f: Field, ok: bool) -> None:
        a = self.answers[f.id]
        a.status = "confirmed" if ok else "pending"
        if not ok:
            a.value = ""

    def reply_is_yes(self, wav: bytes) -> bool | None:
        return yes_no(self.private.transcribe(trim_wav(wav), self.user_lang), self.private)

    # ------------------------------------------------------------------ speaking values back
    def spoken_value(self, f: Field, a: Answer) -> str:
        """How to say the written value in the user's language."""
        v = a.value
        if f.kind in ("phone", "pincode", "sensitive"):
            return " ".join(v)  # digit by digit
        if f.kind == "date" and re.fullmatch(r"\d{2}/\d{2}/\d{4}", v):
            d, m, y = v.split("/")
            months = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                      "October", "November", "December"]
            return self.say(f"{int(d)} {months[int(m) - 1]} {y}", private=True)
        if f.kind == "choice":
            return v if not v.isascii() or self.user_lang == "en" else self.say(v)  # an option label, not PII
        if a.status == "heard" and a.heard and f.kind in ("proper_noun", "address", "description", "text"):
            return a.heard  # their own words; the written (roman / translated) form is shown on screen
        if v.isascii() and self.user_lang != "en" and f.kind in ("proper_noun", "address"):
            return self.private.transliterate(v, self.user_lang, "native")  # a typed roman name, said in their script
        return v

    def confirm_prompt(self, f: Field) -> str:
        a = self.answers[f.id]
        return f"{self.spoken_value(f, a)}. {self.say('Is that right? Please say yes or no.')}"

    # ------------------------------------------------------------------ the end
    def values(self) -> dict[str, str]:
        return {fid: a.value for fid, a in self.answers.items() if a.status in ("confirmed", "typed") and a.value}

    def readback_sentences(self) -> list[str]:
        out = []
        for f in self.queue:
            a = self.answers[f.id]
            label = self.say(_label(f))
            if a.status in ("confirmed", "typed") and a.value:
                out.append(f"{label}: {self.spoken_value(f, a)}.")
            else:
                out.append(f"{label}: {self.say('left empty.')}")
        sensitive = [f for f in self.schema.fields if f.kind == "sensitive" and f.include]
        if sensitive:
            out.append(self.say("Please write these by hand yourself: ") + ", ".join(self.say(_label(f)) for f in sensitive))
        return out

    def readback_audio(self) -> bytes:
        return join_wavs([self.audio(s, private=True) for s in self.readback_sentences()])


def join_wavs(clips: list[bytes]) -> bytes:
    """All indic-speak clips share one format (PCM16, 24 kHz, mono), so joining is appending frames."""
    out = io.BytesIO()
    params = None
    with contextlib.closing(wave.open(out, "wb")) as w:
        for clip in clips:
            with contextlib.closing(wave.open(io.BytesIO(clip), "rb")) as r:
                if params is None:
                    params = r.getparams()
                    w.setparams(params)
                w.writeframes(r.readframes(r.getnframes()))
                w.writeframes(b"\x00\x00" * int(params.framerate * 0.35))  # a short pause between fields
    return out.getvalue()


def trim_wav(wav: bytes, seconds: float = 25.0) -> bytes:
    """indic-transcribe takes about 30 s per request: keep the first `seconds` of a recording."""
    try:
        with contextlib.closing(wave.open(io.BytesIO(wav), "rb")) as r:
            if r.getnframes() <= r.getframerate() * seconds:
                return wav
            params, frames = r.getparams(), r.readframes(int(r.getframerate() * seconds))
    except wave.Error:
        return wav  # not a WAV we can read; let the API decide
    out = io.BytesIO()
    with contextlib.closing(wave.open(out, "wb")) as w:
        w.setparams(params)
        w.writeframes(frames)
    return out.getvalue()


def wav_seconds(wav: bytes) -> float:
    with contextlib.closing(wave.open(io.BytesIO(wav), "rb")) as r:
        return r.getnframes() / float(r.getframerate())

