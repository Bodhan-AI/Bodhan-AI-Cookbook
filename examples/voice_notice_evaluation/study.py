"""Generate answer-blind listening pages and score their JSON exports locally."""

import base64
import io
import json
import random
import re
import secrets
import struct
import wave
from pathlib import Path

CASES = {"A": "4", "B": "3"}
OUTPUTS = Path("outputs")
OPTIONS = [str(hour) for hour in range(1, 13)] + ["ask"]


def check_wav(audio):
    """Validate mono PCM16 and strip metadata before sharing a generated clip."""
    with wave.open(io.BytesIO(audio)) as src:
        size, rate = src.getnframes(), src.getframerate()
        if src.getnchannels() != 1 or src.getsampwidth() != 2 or not 0 < size <= 30 * rate:
            raise ValueError("Expected a mono PCM16 WAV up to 30 seconds long.")
        pcm = src.readframes(size)
    if len(pcm) != 2 * size or not any(abs(v) >= 32 for (v,) in struct.iter_unpack("<h", pcm)):
        raise ValueError("Truncated or silent WAV. Listen to the input before retrying.")
    clean = io.BytesIO()
    with wave.open(clean, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", ""))
        out.writeframes(pcm)
    return clean.getvalue()


def require_fresh_study():
    if any((OUTPUTS / name).exists() for name in ("assignments.json", "returns", "send")):
        raise ValueError(
            "Keep each study together. Move the whole outputs folder aside before starting again."
        )


def prepare(count):
    require_fresh_study()
    groups = ["original"]
    if (OUTPUTS / "replay").exists():
        groups.append("replay")
    block = [(group, order) for group in groups for order in ("AB", "BA")]
    if count < 1 or count % len(block):
        raise ValueError(f"Use a positive multiple of {len(block)} listeners for balanced orders.")
    clips = {}
    for group in groups:
        for case in CASES:
            wav = check_wav((OUTPUTS / group / f"{case}.wav").read_bytes())
            clips[group, case] = base64.b64encode(wav).decode("ascii")

    template = Path("listener.html").read_text(encoding="utf-8")
    send = OUTPUTS / "send"
    send.mkdir()
    (OUTPUTS / "returns").mkdir()
    assignments = {}
    for i in range(count):
        if i % len(block) == 0:
            random.SystemRandom().shuffle(block)
        group, order = block[i % len(block)]
        token = secrets.token_hex(8)
        assignments[token] = [group, order]
        pack = {"id": token, "clips": [clips[group, case] for case in order], "options": OPTIONS}
        page = template.replace("__PACK__", json.dumps(pack))
        (send / f"listen-{i + 1:02}.html").write_text(page, encoding="utf-8")
    (OUTPUTS / "assignments.json").write_text(json.dumps(assignments, indent=2), encoding="utf-8")
    print(f"Give each listener a different file from {send}. Keep assignments.json private.")


def empty_counts():
    return dict(named_lab=0, right=0, wrong=0, ask=0, joint=0)


def summarize(assignments, responses):
    """Count a literal event mention, the time decision and their intersection."""
    seen = set()
    totals = {}
    for response in responses:
        token = response["id"]
        if token not in assignments or token in seen:
            raise ValueError("Unknown or duplicate listener. Check the downloaded files.")
        seen.add(token)
        group, order = assignments[token]
        answers = response["answers"]
        if not isinstance(answers, list) or len(answers) != 2 or order not in ("AB", "BA"):
            raise ValueError("Expected one complete pair per listener.")
        if group not in totals:
            cases = {case: empty_counts() for case in CASES}
            totals[group] = dict(empty_counts(), listeners=0, pair=0, cases=cases)
        counts = totals[group]
        counts["listeners"] += 1
        hits = 0
        for case, answer in zip(order, answers, strict=True):
            event, choice = answer["event"], answer["hour"]
            if not isinstance(event, str) or not event.strip() or choice not in OPTIONS:
                raise ValueError("Missing event or invalid time choice.")
            lab = bool(re.search(r"\b(?:lab|laboratory)\b", event, re.IGNORECASE))
            right = choice == CASES[case]
            decision = "ask" if choice == "ask" else "right" if right else "wrong"
            for row in (counts, counts["cases"][case]):
                row["named_lab"] += lab
                row[decision] += 1
                row["joint"] += lab and right
            hits += lab and right
        counts["pair"] += hits == 2
    if not seen:
        raise ValueError("No answers yet. Save exported JSON files under outputs/returns.")
    return totals


def report(totals):
    for group, counts in sorted(totals.items()):
        n = counts["listeners"]
        print(f"{group} • listeners {n} • answers {2 * n} • both notices fully right {counts['pair']}/{n}")
        print("        Right  Wrong  Ask first  Named lab  Lab + right hour")
        for name, row in [*counts["cases"].items(), ("Total", counts)]:
            print(
                f"{name:6} {row['right']:6} {row['wrong']:6} {row['ask']:10} {row['named_lab']:10} {row['joint']:17}"
            )


def score():
    assignments = json.loads((OUTPUTS / "assignments.json").read_text(encoding="utf-8"))
    responses = [
        json.loads(p.read_text(encoding="utf-8")) for p in sorted((OUTPUTS / "returns").glob("*.json"))
    ]
    totals = summarize(assignments, responses)
    print(f"Complete returns {len(responses)}/{len(assignments)}")
    report(totals)


def demo():
    print("Synthetic answers only. A and B both mention 3 then 4.")
    assignments = {"one": ("last number", "AB"), "two": ("follow the correction", "BA")}
    answers = [
        {"id": "one", "answers": [{"event": "lab", "hour": "4"}, {"event": "lab", "hour": "4"}]},
        {"id": "two", "answers": [{"event": "lab", "hour": "3"}, {"event": "lab", "hour": "4"}]},
    ]
    report(summarize(assignments, answers))
