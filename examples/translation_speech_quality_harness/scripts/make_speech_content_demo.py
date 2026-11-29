import json
from pathlib import Path

from bodhan_eval.budget import configure_budget
from bodhan_eval.synthesis import synthesize_wav


recipe = Path(__file__).resolve().parent.parent
output = recipe / "outputs" / "speech_content_demo"
output.mkdir(parents=True, exist_ok=True)

script = "कक्षा नौ बजे शुरू होती है।"
words = script.split()
omitted = " ".join(script.rstrip("।").split()[-2:])
start = script.rindex(omitted)

variants = [
    (
        "omission",
        " ".join(words[:-2]),
        {
            "type": "speech_omission",
            "severity": "major",
            "field": "expected_speech_text",
            "span": [start, start + len(omitted)],
            "span_unit": "characters",
        },
    ),
    (
        "repetition",
        " ".join(words[:3] + words),
        {"type": "speech_repetition", "severity": "major"},
    ),
]

configure_budget(0.25)
rows = []

for kind, spoken_text, label in variants:
    filename = f"{kind}.wav"
    (output / filename).write_bytes(synthesize_wav(spoken_text, "hi"))
    rows.append({
        "id": f"speech-demo-{kind}-hi",
        "source": "Class starts at nine.",
        "lang": "hi",
        "speech_text": script,
        "audio": filename,
        "labels": [label],
        "label_origin": "injected",
    })

(output / "data.jsonl").write_text(
    "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
    encoding="utf-8",
)
print("Created outputs/speech_content_demo/data.jsonl and two WAVs.")