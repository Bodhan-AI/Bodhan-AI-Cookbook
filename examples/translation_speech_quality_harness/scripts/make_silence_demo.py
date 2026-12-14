import json
import wave
from pathlib import Path


recipe = Path(__file__).resolve().parent.parent
cookbook = recipe.parent.parent
source = cookbook / "sample_data" / "sample_hindi.wav"
output = recipe / "outputs" / "speech_demo"
output.mkdir(parents=True, exist_ok=True)

with wave.open(str(source), "rb") as audio:
    params = audio.getparams()
    frame_count = audio.getnframes()
    samples = audio.readframes(frame_count)

rate = params.framerate
frame_bytes = params.nchannels * params.sampwidth
if params.sampwidth != 2 or frame_count <= rate:
    raise SystemExit("Expected a 16-bit PCM WAV longer than one second.")

start = 1
duration = 2
offset = start * rate * frame_bytes
silence = bytes(duration * rate * frame_bytes)

with wave.open(str(output / "silent_gap.wav"), "wb") as audio:
    audio.setparams(params)
    audio.writeframes(samples[:offset] + silence + samples[offset:])

row = {
    "id": "speech-demo-silent-gap-hi",
    "source": "Hindi speech sample from the Bodhan AI Cookbook.",
    "lang": "hi",
    "audio": "silent_gap.wav",
    "labels": [{
        "type": "garbled_audio",
        "severity": "major",
        "field": "audio",
        "span": [start, start + duration],
        "span_unit": "seconds",
    }],
    "label_origin": "injected",
}

(output / "data.jsonl").write_text(
    json.dumps(row, ensure_ascii=False) + "\n",
    encoding="utf-8",
)
print("Created outputs/speech_demo/data.jsonl and silent_gap.wav.")