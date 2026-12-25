"""Prompt Doctor - check that a scripted Indic voice prompt survives being heard.

For every prompt in a sheet: synthesise it with indic-speak, transcribe the audio back with
indic-transcribe, and check whether the facts a caller must hear (amount, date, ID) are still in
the transcript. Writes a report, the audio and the transcripts, and estimates Bodhan spend from
Bodhan's published rates (https://console.bodhan.ai/pricing).

    python prompt_doctor.py check --sheet sample_data/prompts.json --out outputs/check
    python prompt_doctor.py fix   --sheet sample_data/prompts.json --out outputs/fixed
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path

import httpx

BASE_URL = "https://api.bodhan.ai"
SPEAK_MODEL = "indic-speak"
TRANSCRIBE_MODEL = "indic-transcribe"
SPEAK_CHAR_LIMIT = 220  # indic-speak accepts about one or two sentences per request

# Bodhan's published rates, used only to estimate spend for the run report.
RATE_SPEAK_INR_PER_10K_CHARS = 6.0
RATE_TRANSCRIBE_INR_PER_MINUTE = 0.10

DIGITS = str.maketrans(
    "०१२३४५६७८९௦௧௨௩௪௫௬௭௮௯೦೧೨೩೪೫೬೭೮೯০১২৩৪৫৬৭৮৯",
    "0123456789" * 4,
)
PUNCT = re.compile(r"[\s\-_.,:;!?\"'()\[\]{}|/\\]+")


def normalize(text: str) -> str:
    """Lower-case, fold Indic digits to ASCII, drop punctuation and spacing.

    Comparing prompts to transcripts is a string check, so spacing and punctuation must not
    decide the result.
    """
    return PUNCT.sub("", text.translate(DIGITS).lower())


def entity_found(transcript: str, forms: list[str]) -> bool:
    heard = normalize(transcript)
    return any(normalize(form) in heard for form in forms if form.strip())


def similarity(source: str, transcript: str) -> float:
    return round(difflib.SequenceMatcher(None, normalize(source), normalize(transcript)).ratio(), 3)


# ---------------------------------------------------------------------------
# Bodhan calls
# ---------------------------------------------------------------------------


@dataclass
class Client:
    speak_key: str
    transcribe_key: str
    timeout: float = 120.0
    http: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=120.0))
    speak_chars: int = 0
    audio_seconds: float = 0.0

    def speak(self, text: str, lang: str, voice: str, style: str | None, dest: Path) -> None:
        frames = []
        segments = split_for_speak(text)
        for index, segment in enumerate(segments):
            body = {
                "model": SPEAK_MODEL,
                "input": segment,
                "voice": voice,
                "instructions": json.dumps({"lang": lang}),
            }
            if style:
                body["style"] = style
            response = self.http.post(
                f"{BASE_URL}/v1/audio/speech",
                headers={"Authorization": f"Bearer {self.speak_key}"},
                json=body,
            )
            if response.status_code == 429:
                raise SystemExit("Bodhan rate limit or budget hit (429). Stop, check the console, retry later.")
            response.raise_for_status()
            part = dest.with_name(f"{dest.stem}.part{index}.wav")
            part.write_bytes(response.content)
            frames.append(part)
            self.speak_chars += len(segment)
        join_wavs(frames, dest)
        for part in frames:
            part.unlink(missing_ok=True)
        self.audio_seconds += wav_seconds(dest)

    def transcribe(self, audio: Path, lang: str) -> str:
        with audio.open("rb") as handle:
            response = self.http.post(
                f"{BASE_URL}/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.transcribe_key}"},
                data={"model": TRANSCRIBE_MODEL, "language": lang},
                files={"file": (audio.name, handle, "audio/wav")},
            )
        if response.status_code == 429:
            raise SystemExit("Bodhan rate limit or budget hit (429). Stop, check the console, retry later.")
        response.raise_for_status()
        return response.json().get("text", "")

    def estimate_inr(self) -> float:
        speak = self.speak_chars / 10_000 * RATE_SPEAK_INR_PER_10K_CHARS
        transcribe = self.audio_seconds / 60 * RATE_TRANSCRIBE_INR_PER_MINUTE
        return round(speak + transcribe, 4)


def split_for_speak(text: str) -> list[str]:
    """indic-speak takes about one or two sentences; split long prompts on sentence ends."""
    if len(text) <= SPEAK_CHAR_LIMIT:
        return [text]
    pieces, current = [], ""
    for sentence in re.split(r"(?<=[।.!?])\s+", text):
        if len(current) + len(sentence) + 1 <= SPEAK_CHAR_LIMIT:
            current = f"{current} {sentence}".strip()
        else:
            if current:
                pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    return pieces


def join_wavs(paths: list[Path], dest: Path) -> None:
    with wave.open(str(paths[0]), "rb") as first:
        params = first.getparams()
    with wave.open(str(dest), "wb") as out:
        out.setparams(params)
        for path in paths:
            with wave.open(str(path), "rb") as part:
                out.writeframes(part.readframes(part.getnframes()))


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / handle.getframerate()


def to_16k(src: Path, dest: Path) -> Path:
    """indic-transcribe wants 16 kHz mono WAV; indic-speak returns 24 kHz."""
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ac", "1", "-ar", "16000", str(dest)],
            check=True,
        )
    except FileNotFoundError as exc:
        raise SystemExit("ffmpeg is required to resample audio to 16 kHz. Install it and re-run.") from exc
    return dest


# ---------------------------------------------------------------------------
# the check itself
# ---------------------------------------------------------------------------


def check_sheet(sheet: dict, client: Client, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for prompt in sheet["prompts"]:
        variants = [("text", prompt["text"])]
        if prompt.get("spoken"):
            variants.append(("spoken", prompt["spoken"]))
        for variant_name, text in variants:
            stem = f"{prompt['id']}_{variant_name}"
            wav = out / f"{stem}.wav"
            client.speak(text, prompt["lang"], prompt["voice"], prompt.get("style"), wav)
            wav16 = to_16k(wav, out / f"{stem}.16k.wav")
            heard = client.transcribe(wav16, prompt["lang"])
            (out / f"{stem}.txt").write_text(heard, encoding="utf-8")
            entities = []
            for entity in prompt["expect"]:
                found = entity_found(heard, entity["forms"])
                entities.append({"label": entity["label"], "found": found})
            results.append(
                {
                    "id": prompt["id"],
                    "variant": variant_name,
                    "lang": prompt["lang"],
                    "voice": prompt["voice"],
                    "style": prompt.get("style"),
                    "text": text,
                    "heard": heard,
                    "entities": entities,
                    "entity_recall": round(sum(e["found"] for e in entities) / len(entities), 3),
                    "similarity": similarity(text, heard),
                    "audio": wav.name,
                }
            )
    report = {"prompts": results, "estimated_spend_inr": client.estimate_inr()}
    write_report(report, out)
    return report


def write_report(report: dict, out: Path) -> None:
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# Prompt Doctor report",
        "",
        "| prompt | variant | lang | voice | entity recall | similarity | missing |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["prompts"]:
        missing = ", ".join(e["label"] for e in row["entities"] if not e["found"]) or "-"
        lines.append(f"| {row['id']} | {row['variant']} | {row['lang']} | {row['voice']} | {row['entity_recall']:.0%} | {row['similarity']} | {missing} |")
    lines += ["", "## What was heard", ""]
    for row in report["prompts"]:
        lines += [f"### {row['id']} ({row['variant']}, {row['lang']}, voice {row['voice']})", "", f"- said: {row['text']}", f"- heard: {row['heard']}", ""]
    lines += [
        f"Estimated Bodhan spend: Rs {report['estimated_spend_inr']} "
        "(speak at Rs 6 per 10k characters, transcribe at Rs 0.10 per audio minute, "
        "Bodhan's published rates; a planner or your own code is not included)."
    ]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# mechanical fixes
# ---------------------------------------------------------------------------

IDENTIFIER = re.compile(r"\b([A-Z]{2,4})[- ]?(\d{4,})\b")


def fix_prompt(prompt: dict) -> tuple[str, list[str]]:
    """Apply the rewrites that never change meaning.

    Identifiers are spaced so the voice reads them digit by digit instead of as one number, and
    anything over the speak limit is split. Numbers written as digits inside an Indic sentence
    are reported, not rewritten: the words are the author's call, and the sheet's `spoken`
    variant is where the result is checked.
    """
    text = prompt["text"]
    notes = []
    fixed, count = IDENTIFIER.subn(lambda m: f"{' '.join(m.group(1))} {' '.join(m.group(2))}", text)
    if count:
        text = fixed
        notes.append(f"spaced {count} identifier(s) so they are read digit by digit")
    if re.search(r"\d", text):
        notes.append("digits remain: write amounts and dates as words in the target language (add a `spoken` variant to the sheet and check it)")
    if len(text) > SPEAK_CHAR_LIMIT:
        notes.append(f"longer than {SPEAK_CHAR_LIMIT} characters; it will be split at sentence ends")
    return text, notes


def fix_sheet(sheet: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    fixed = json.loads(json.dumps(sheet))
    notes = {}
    for prompt in fixed["prompts"]:
        text, prompt_notes = fix_prompt(prompt)
        prompt["text"] = text
        notes[prompt["id"]] = prompt_notes
    (out / "prompts.fixed.json").write_text(json.dumps(fixed, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# Prompt Doctor fixes", ""]
    for prompt_id, prompt_notes in notes.items():
        lines.append(f"## {prompt_id}")
        lines += [f"- {note}" for note in prompt_notes] or ["- nothing to change"]
        lines.append("")
    (out / "fixes.md").write_text("\n".join(lines), encoding="utf-8")
    return {"notes": notes, "out": str(out / "prompts.fixed.json")}


# ---------------------------------------------------------------------------


def load_env(path: Path) -> dict:
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def build_client(env: dict) -> Client:
    fallback = os.environ.get("BODHAN_API_KEY") or env.get("BODHAN_API_KEY")
    speak_key = os.environ.get("BODHAN_SPEAK_KEY") or env.get("BODHAN_SPEAK_KEY") or fallback
    transcribe_key = os.environ.get("BODHAN_TRANSCRIBE_KEY") or env.get("BODHAN_TRANSCRIBE_KEY") or fallback
    if not speak_key or not transcribe_key:
        raise SystemExit("Set BODHAN_SPEAK_KEY and BODHAN_TRANSCRIBE_KEY (or one BODHAN_API_KEY) in .env or the environment.")
    return Client(speak_key=speak_key, transcribe_key=transcribe_key)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["check", "fix"])
    parser.add_argument("--sheet", required=True, help="prompt sheet (JSON)")
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--env-file", default=".env")
    args = parser.parse_args(argv)

    sheet = json.loads(Path(args.sheet).read_text(encoding="utf-8"))
    out = Path(args.out)
    if args.command == "fix":
        result = fix_sheet(sheet, out)
        print(f"wrote {result['out']}")
        return 0

    client = build_client(load_env(Path(args.env_file)))
    report = check_sheet(sheet, client, out)
    for row in report["prompts"]:
        missing = [e["label"] for e in row["entities"] if not e["found"]]
        print(f"{row['id']:24} {row['variant']:7} recall={row['entity_recall']:.0%} similarity={row['similarity']} missing={missing or '-'}")
    print(f"estimated Bodhan spend: Rs {report['estimated_spend_inr']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
