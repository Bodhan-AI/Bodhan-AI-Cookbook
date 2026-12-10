"""Stage 4: spoken text -> one WAV per question (plus one per VI alternative) with indic-speak.

    python tts.py outputs/SocialScience-SQP_hi              # whole paper
    python tts.py outputs/SocialScience-SQP_hi --questions 1-3

Reads paper.json + speakable.json, writes audio/qNN.wav (and qNN_vi.wav) and audio.json.
"""

import argparse
import hashlib
import io
import json
import re
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bodhan
from verbalise import en_number, hi_number

CACHE = Path(__file__).parent / "outputs" / "cache" / "tts"
VOICE = "Kavya"  # speaks both Hindi and English
MAX_CHARS = 200  # indic-speak silently cuts audio at 30.5 s; 200 chars is about 15 s
WORKERS = 2  # indic-speak allows about two quick requests, then asks for a 5 s wait (Retry-After)
PAUSE_MS = {"header": 700, "item": 600, "option": 350, "chunk": 150}

# A line that starts a new item gets its own clip and a pause before it.
OPTION_START = re.compile(r"^\(?(?:[A-D]|[क-घ])\)?[.)]?\s|^(?:एक|दो|तीन|चार|one|two|three|four)\.\s")
ITEM_START = re.compile(r"^\(?(?:[ivx]+|[a-e]|एक|दो|तीन|चार|पाँच|छह|one|two|three|four|five|six)\)\s|^(?:भाग|Part)\s|^(?:अथवा|या|OR)$")


# indic-speak quirks found by the round trip (step 19): text in parentheses is often dropped ("C. (three), (four)"
# comes back as 0.3 s of "C"), a bare option letter at the start of a clip is swallowed, and a lone "OR" is
# mumbled. These rewrites change only what is sent to the voice, not the text on screen.
LEADING_LETTER = re.compile(r"^\(?([A-Da-d]|[क-घ])\s*[.):]\.?\s*(?=\S)")
LETTER_WORD = {("hi", True): "विकल्प", ("hi", False): "भाग", ("en", True): "Option", ("en", False): "Part"}
DASH_RUN = re.compile(r"(?:\s*[-_–—]){4,}\s*")  # "- - - - -" answer lines, "______" blanks
BLANK = {"hi": " रिक्त स्थान ", "en": " blank "}


def _letter(m: re.Match, lang: str, options: bool) -> str:
    # The voice reads "Part C" / "Part D" as Roman numerals ("Part one hundred"), but "Part c" correctly.
    letter = m.group(1).upper() if options else m.group(1).lower()
    return f"{LETTER_WORD[lang, options]} {letter}: "


def for_voice(text: str, lang: str, options: bool) -> str:
    """Rewrite one segment so indic-speak reads all of it; `options` says whether letters mark MCQ options."""
    if lang == "en" and text.strip() == "OR":
        return "Or, the other choice:"
    text = LEADING_LETTER.sub(lambda m: _letter(m, lang, options), text)
    # Answer lines at either end are dropped (spoken, they come out as babble); a blank inside a sentence is said.
    text = DASH_RUN.sub(BLANK[lang], re.sub(rf"^{DASH_RUN.pattern}|{DASH_RUN.pattern}$|\s*[-–—]\s*$", "", text))
    text = re.sub(r"\s*[()]\s*", ", ", text)  # "(capital R capital R)" -> ", capital R capital R,"
    text = re.sub(r"(?:,\s*)+", ", ", text)
    text = re.sub(r"([:।.?!])\s*,\s*", r"\1 ", text)
    text = re.sub(r",\s*([.?!।:])", r"\1", text)
    return text.strip(" ,")


def header(number: int, marks: int | None, lang: str) -> str:
    if lang == "hi":
        said = f"प्रश्न {hi_number(number)}।"
        return said + (f" {hi_number(marks)} अंक।" if marks else " इस प्रश्न के अंक पढ़े नहीं जा सके।")
    said = f"Question {en_number(number)}."
    if not marks:
        return said + " The marks for this question could not be read."
    return said + f" {en_number(marks)} mark{'s' if marks > 1 else ''}."


VI_HEADER = {"hi": "दृष्टिबाधित विद्यार्थियों के लिए।", "en": "For visually impaired candidates."}


def segments(lines: list[str]) -> list[tuple[str, int, int, int]]:
    """Visual lines -> (text, pause before it, first line, last line). Lines that don't start an item continue it."""
    out: list[tuple[str, int, int, int]] = []
    for i, line in enumerate(lines):
        if not out:
            out.append((line, PAUSE_MS["header"], i, i))
        elif OPTION_START.match(line):
            out.append((line, PAUSE_MS["option"], i, i))
        elif ITEM_START.match(line) or ITEM_START.match(out[-1][0]):
            out.append((line, PAUSE_MS["item"], i, i))
        else:
            out[-1] = (f"{out[-1][0]} {line}", out[-1][1], out[-1][2], i)
    return out


def chunks(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Split at sentence ends, else commas, else spaces, so no request exceeds `limit` characters."""
    if len(text) <= limit:
        return [text]
    for sep in (r"(?<=[।.?!])\s+", r"(?<=[,;:])\s+", r"\s+"):
        pieces = re.split(sep, text)
        if len(pieces) > 1:
            break
    else:
        return [text[i : i + limit] for i in range(0, len(text), limit)]  # one unbroken word
    out: list[str] = []
    for piece in pieces:
        for part in chunks(piece, limit):
            if out and len(out[-1]) + 1 + len(part) <= limit:
                out[-1] += " " + part
            else:
                out.append(part)
    return out


def _cache_path(text: str, lang: str) -> Path:
    return CACHE / f"{hashlib.sha256(f'{VOICE}|{lang}|{text}'.encode()).hexdigest()}.wav"


def synth(text: str, lang: str) -> bytes:
    path = _cache_path(text, lang)
    if path.exists():
        return path.read_bytes()
    body = {"model": "indic-speak", "input": text, "voice": VOICE, "instructions": json.dumps({"lang": lang})}
    audio = bodhan.post("SPEAK", "/v1/audio/speech", json=body).content
    if not audio.startswith(b"RIFF"):  # the API labels its WAV as audio/mpeg, so check the bytes, not the header
        raise ValueError(f"indic-speak returned non-WAV audio for {text[:40]!r}")
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_bytes(audio)
    return audio


def stitch(parts: list[tuple[bytes, int]], dest: Path) -> tuple[float, list[float]]:
    """Join WAV clips (all PCM16 24 kHz mono) with silence before each; returns seconds and each clip's start."""
    frames, starts, params = [], [], None
    for audio, pause_ms in parts:
        with wave.open(io.BytesIO(audio)) as w:
            params = params or w.getparams()
            frames.append(b"\0" * (int(params.framerate * pause_ms / 1000) * params.sampwidth * params.nchannels))
            starts.append(sum(map(len, frames)))
            frames.append(w.readframes(w.getnframes()))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dest), "wb") as w:
        w.setparams(params)
        w.writeframes(b"".join(frames))
    rate = params.framerate * params.sampwidth * params.nchannels
    return sum(map(len, frames)) / rate, [round(s / rate, 2) for s in starts]


def plan(first: str, lines: list[str], lang: str, options: bool = False) -> list[tuple[str, int, tuple | None]]:
    """(chunk text, pause before it, cue) for one audio file: the header, then each item split into chunks.
    The cue is (first line, last line) on the first chunk of each item, for captions and "repeat sentence"."""
    out: list[tuple[str, int, tuple | None]] = [(first, 0, None)]
    for text, pause, a, b in segments(lines):
        said = for_voice(text, lang, options)
        for i, piece in enumerate(chunks(said) if said else []):  # answer lines alone: nothing to say
            out.append((piece, pause if i == 0 else PAUSE_MS["chunk"], (a, b) if i == 0 else None))
    return out


def build(paper_dir: Path, only: set[int] | None = None) -> dict:
    paper = json.loads((paper_dir / "paper.json").read_text(encoding="utf-8"))
    spoken = json.loads((paper_dir / "speakable.json").read_text(encoding="utf-8"))
    lang = spoken["lang"]
    meta = {q["number"]: q for s in paper["sections"] for q in s["questions"]}

    files = {}  # destination -> plan
    for q in spoken["questions"]:
        n = q["number"]
        if only and n not in only:
            continue
        files[paper_dir / "audio" / f"q{n:02d}.wav"] = plan(header(n, meta[n]["marks"], lang), q["lines"], lang,
                                                            options=bool(meta[n]["options"]))
        if q["vi_lines"]:
            files[paper_dir / "audio" / f"q{n:02d}_vi.wav"] = plan(VI_HEADER[lang], q["vi_lines"], lang)

    texts = {t for p in files.values() for t, _, _ in p}
    todo = sorted(t for t in texts if not _cache_path(t, lang).exists())
    print(f"{len(files)} files, {len(texts)} chunks ({len(todo)} new, {sum(map(len, todo))} characters to send)")
    with ThreadPoolExecutor(WORKERS) as pool:
        for i, _ in enumerate(pool.map(lambda t: synth(t, lang), todo), 1):
            if i % 20 == 0 or i == len(todo):
                print(f"  {i}/{len(todo)} chunks")

    manifest = {"lang": lang, "voice": VOICE, "chars_sent": sum(map(len, todo)), "questions": []}
    long_clips = []
    for dest, p in files.items():
        clips = [(synth(t, lang), pause) for t, pause, _ in p]
        for (audio, _), (text, _, _) in zip(clips, p, strict=True):
            with wave.open(io.BytesIO(audio)) as w:
                if w.getnframes() / w.getframerate() >= 30:  # at the cut-off: text may have been dropped
                    long_clips.append(text)
        seconds, starts = stitch(clips, dest)
        n, vi = int(dest.stem[1:3]), dest.stem.endswith("_vi")
        cues = [[t, *cue] for t, (_, _, cue) in zip(starts, p, strict=True) if cue]  # [start s, first line, last line]
        manifest["questions"].append({"number": n, "vi": vi, "file": f"audio/{dest.name}", "seconds": round(seconds, 1),
                                      "cues": cues})
    manifest["possibly_cut"] = long_clips
    (paper_dir / "audio.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def _range(text: str) -> set[int]:
    out = set()
    for part in text.split(","):
        a, _, b = part.partition("-")
        out |= set(range(int(a), int(b or a) + 1))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("paper_dir", type=Path)
    ap.add_argument("--questions", type=_range, help="e.g. 1-3,9")
    args = ap.parse_args()
    m = build(args.paper_dir, args.questions)
    total = sum(q["seconds"] for q in m["questions"])
    print(f"-> {len(m['questions'])} files, {total / 60:.1f} min of audio, {m['chars_sent']} characters sent")
    for text in m["possibly_cut"]:
        print("  !! clip reached 30 s, may be cut:", text[:80])
