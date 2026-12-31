"""Does moving 'nahi' change the time English listeners choose? Run from this directory."""

import argparse
import json
import os
import re
import sys
import wave
from pathlib import Path

import requests
from dotenv import load_dotenv
from study import CASES, OUTPUTS, check_wav, demo, prepare, require_fresh_study, score

BASE = "https://api.bodhan.ai/v1"


def post(path, key, **kwargs):
    response = requests.post(
        BASE + path, headers={"Authorization": f"Bearer {key}"}, timeout=60, allow_redirects=False, **kwargs
    )
    if response.status_code == 429:
        raise ValueError("Rate or credit limit reached. Check your balance and wait before retrying.")
    if response.status_code != 200:
        raise ValueError(
            f"{path} returned HTTP {response.status_code}. Check model access and API reference."
        )
    return response


def transcribe(audio, key):
    data = post(
        "/audio/transcriptions",
        key,
        files={"file": ("notice.wav", audio, "audio/wav")},
        data={"model": "indic-transcribe", "language": "hi"},
    ).json()
    return checked_text(data["text"])


def translate(text, key):
    data = post(
        "/chat/completions",
        key,
        json={
            "model": "indic-translate",
            "messages": [{"role": "user", "content": text}],
            "source_language_code": "hi",
            "target_language_code": "en",
            "max_output_tokens": 128,
        },
    ).json()
    choice = data["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError("Incomplete translation.")
    return checked_text(choice["message"]["content"])


def checked_text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Empty transcript or translation.")
    return value.strip()


def speak(text, key):
    audio = post(
        "/audio/speech",
        key,
        json={
            "model": "indic-speak",
            "input": text,
            "voice": "Amit",
            "instructions": json.dumps({"lang": "en"}),
        },
    ).content
    check_wav(audio)
    return audio


def edited_transcripts(old, new):
    """Reject missing or ambiguous matches in either notice before spending credits."""
    if not old.strip() or not new.strip() or old == new or any(c.isspace() for c in old + new):
        raise ValueError("Specify two different single words.")
    pattern = re.compile(r"(?<!\S)" + re.escape(old) + r"(?=\s|[।,.!?]|$)")
    result = {}
    for case in CASES:
        source = OUTPUTS / "original"
        check_wav((source / f"{case}.wav").read_bytes())
        text = json.loads((source / f"{case}.json").read_text(encoding="utf-8"))["transcript"]
        result[case], count = pattern.subn(lambda _: new, text)
        if count != 1:
            raise ValueError(
                f"Expected exactly one occurrence of {old!r} in {case}. Inspect the transcripts."
            )
    return result


def generate(args):
    if not args.allow_api:
        raise ValueError("Review the inputs and credit cost before adding --allow-api.")
    replay = args.command == "replay"
    folder = OUTPUTS / ("replay" if replay else "original")
    require_fresh_study()
    if folder.exists() or (not replay and (OUTPUTS / "replay").exists()):
        raise ValueError("Keeping existing output. Move the whole run aside before repeating it.")

    load_dotenv(".env")
    keys = {}
    for model in ["translate", "speak"] if replay else ["transcribe", "translate", "speak"]:
        name = f"BODHAN_{model.upper()}_KEY"
        keys[model] = os.getenv(name, "").strip() or os.getenv("BODHAN_API_KEY", "").strip()
        if not keys[model]:
            raise ValueError(f"Set {name} or BODHAN_API_KEY.")

    if replay:
        transcripts = edited_transcripts(*args.replace)
    else:
        inputs = {case: check_wav(Path(f"sample_data/{case}.wav").read_bytes()) for case in CASES}

    folder.mkdir(parents=True)
    for case in CASES:
        text = transcripts[case] if replay else transcribe(inputs[case], keys["transcribe"])
        english = translate(text, keys["translate"])
        trace = {"transcript": text, "translation": english}
        (folder / f"{case}.json").write_text(
            json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (folder / f"{case}.wav").write_bytes(speak(english, keys["speak"]))
        print(f"{case}  {text}  →  {english}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Score synthetic answers without making any API calls.")
    run = commands.add_parser(
        "run", help="Transcribe and translate A.wav and B.wav, then synthesize English."
    )
    replay = commands.add_parser("replay", help="Change one word in both transcripts and regenerate English.")
    replay.add_argument("--replace", nargs=2, required=True, metavar=("OLD", "NEW"))
    for command in (run, replay):
        command.add_argument("--allow-api", action="store_true", help="Allow uploads and paid API calls.")
    packs = commands.add_parser("prepare", help="Generate one offline page per listener.")
    packs.add_argument("--listeners", type=int, default=8)
    commands.add_parser("score", help="Score downloaded answers from outputs/returns.")
    args = parser.parse_args()
    if args.command == "demo":
        demo()
    elif args.command == "prepare":
        prepare(args.listeners)
    elif args.command == "score":
        score()
    else:
        generate(args)


if __name__ == "__main__":
    try:
        main()
    except requests.RequestException:
        sys.exit("Network or response error. Inspect the saved files and check usage before retrying.")
    except (OSError, ValueError, wave.Error, EOFError) as exc:
        sys.exit(f"Stopped. {exc}")
    except (KeyError, IndexError, TypeError):
        sys.exit("Unexpected response or file format. Check the saved files and API reference.")
