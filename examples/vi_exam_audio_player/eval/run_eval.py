"""Scripted evaluation: no labels, no listening. Reads what `main.py build` wrote to outputs/.

    python eval/run_eval.py            # every built paper -> eval/results.md

Self-consistency: each paper against its own General Instructions, its audio and its player,
then each Hindi paper against its English twin (CBSE sets both from one paper, so questions,
marks, options and VI alternatives must agree; a disagreement points at a parsing error).

Marking scheme: CBSE's marking-scheme PDF is a table (question number | answer | marks). The
digits in its text layer are clean even where Hindi text is garbled, so the (question, marks)
pairs are read by position, no OCR, and compared with each parsed paper.

OCR accuracy: each English paper is parsed a second time from its cached indic-ocr output and
compared with the clean PDF text layer, question by question (found, marks, character error
rate). This measures what the Hindi papers, which only have OCR, are built on.

Pronunciation round trip: every speech clip goes back through indic-transcribe and the words
are compared with the text that was sent (word error rate per question, worst 5 flagged).

Cost and time: each paper's billed units (OCR pages, speech characters, audio minutes) at Bodhan's
list prices, and build time from the throughput seen in the cache (file write times), no API calls.

Voice commands: every command phrase is voiced by indic-speak and recognised offline by the same Vosk model and
grammar the player uses, clean and with noise mixed in at 10 dB SNR; then sentences read from the papers must not
be taken for a command (false triggers). Needs `pip install vosk==0.3.44` (test only) and `python voice.py fetch`.

    python eval/run_eval.py --asr      # also transcribe clips not yet in outputs/cache/asr (billed)
    python eval/run_eval.py --voice    # also voice command phrases not yet in outputs/cache/tts (billed, about ₹1)
"""

import array
import io
import itertools
import json
import random
import re
import statistics
import subprocess
import sys
import tarfile
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pypdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bodhan  # noqa: E402
import structure  # noqa: E402
import tts  # noqa: E402
import verbalise  # noqa: E402
import voice  # noqa: E402

OUTPUTS = ROOT / "outputs"
RESULTS = Path(__file__).parent / "results.md"
LATIN = re.compile(r"[A-Za-z]")
SAMPLE_DATA = ROOT / "sample_data"
SCHEME_NUMBER = re.compile(r"(\d{1,2})\s*([A-Bअबकख])?\s*\.?")  # "7A.", "12.", "17B"
EDGE = 0.15  # question numbers sit in the left 15% of the page, marks in the right 20%
MAX_QUESTION_MARKS = 5
ROW_SLACK = 6  # points: a marks figure can sit a little above its question number
ASR_CACHE = OUTPUTS / "cache" / "asr"
# Words only: punctuation and the danda go; nukta and chandrabindu are spelling variants the ear can't separate.
ASR_FAILED = re.compile(r"(.)\1{20,}")  # a transcript that is one character repeated
NOT_WORD = re.compile(r"[^\w\u0900-\u0963\u0966-\u097F]+")
# Bodhan list prices, https://console.bodhan.ai/#pricing, read Dec 3 2026 (₹).
PRICE_OCR_PAGE = 0.20
PRICE_SPEECH_CHAR = 6 / 10_000
PRICE_TRANSCRIBE_MIN = 0.10
SESSION_GAP = 300  # seconds: a longer pause between two cache writes is a new run, not throughput
PLAYER_DATA = re.compile(r'<script type="application/json" id="paper">(.*?)</script>', re.S)


def load(paper_dir: Path) -> structure.Paper:
    p = json.loads((paper_dir / "paper.json").read_text(encoding="utf-8"))
    p["sections"] = [
        structure.Section(s["name"], s.get("title", ""), [structure.Question(**q) for q in s["questions"]])
        for s in p["sections"]
    ]
    return structure.Paper(**p)


def paper_checks(paper_dir: Path) -> dict[str, list[str]]:
    """Check name -> failures for one built paper. Empty lists pass."""
    paper = load(paper_dir)
    qs = paper.questions()
    hindi = paper.lang == "hi"
    out = {"structure (instructions)": structure.check(paper)}

    # A 1-mark question with options is multiple choice; every CBSE MCQ has four.
    out["MCQ options"] = [f"Q{q.number}: {len(q.options)} options" for q in qs if q.options and len(q.options) != 4]
    out["VI alternatives"] = [f"Q{q.number}: VI text but no replacement rule" for q in qs if q.vi_lines and not q.vi_replaces]

    spoken = json.loads((paper_dir / "speakable.json").read_text(encoding="utf-8"))
    speech = [f"unreadable: {p}" for p in spoken["problems"]]
    if hindi:
        speech += [f"Q{q['number']}: Latin letters left: {line[:60]}"
                   for q in spoken["questions"] for line in q["lines"] + q["vi_lines"] if LATIN.search(line)]
    out["spoken text"] = speech

    audio_path = paper_dir / "audio.json"
    if audio_path.exists():
        audio = json.loads(audio_path.read_text(encoding="utf-8"))
        have = {(a["number"], a["vi"]) for a in audio["questions"] if (paper_dir / a["file"]).exists()}
        need = {(q.number, False) for q in qs} | {(q.number, True) for q in qs if q.vi_lines}
        out["audio files"] = ([f"Q{n}{' (VI)' if vi else ''}: no audio file" for n, vi in sorted(need - have)]
                              + [f"clip may be cut at 30 s: {t[:60]}" for t in audio["possibly_cut"]])
    else:
        out["audio files"] = ["not built (run without --no-audio)"]

    page = (paper_dir / "player.html").read_text(encoding="utf-8")
    match = PLAYER_DATA.search(page)
    if not match:
        out["player"] = ["player.html has no paper data"]
        return out
    data = json.loads(match.group(1).replace("<\\/", "</"))
    played = [q["number"] for q in data["questions"]]
    out["player"] = [] if played == [q.number for q in qs] else [f"player has questions {played}, paper has {len(qs)}"]
    if audio_path.exists():
        out["player"] += [f"Q{q['number']}: player has no audio" for q in data["questions"] if not q["audio"]]
    return out


def twin_checks(en: structure.Paper, hi: structure.Paper) -> list[str]:
    """Hindi vs English edition of the same paper. Each string is one disagreement."""
    a, b = {q.number: q for q in en.questions()}, {q.number: q for q in hi.questions()}
    diffs = [f"Q{n}: only in the {'English' if n in a else 'Hindi'} paper" for n in sorted(a.keys() ^ b.keys())]
    for n in sorted(a.keys() & b.keys()):
        e, h = a[n], b[n]
        if e.marks != h.marks:
            diffs.append(f"Q{n}: marks {e.marks} (English) vs {h.marks} (Hindi)")
        if len(e.options) != len(h.options):
            diffs.append(f"Q{n}: {len(e.options)} options (English) vs {len(h.options)} (Hindi)")
        if e.vi_replaces != h.vi_replaces:
            diffs.append(f"Q{n}: VI alternative {e.vi_replaces} (English) vs {h.vi_replaces} (Hindi)")
    return diffs


def papers_table(dirs: list[Path]) -> list[str]:
    lines = ["## Papers built (step 15)", "",
             "| Paper | Read from | Questions (found / stated) | Marks (found / stated) | Marks missing "
             "| MCQs | VI alternatives | Audio files | Audio (min) |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for d in dirs:
        paper, qs = load(d), load(d).questions()
        audio = json.loads((d / "audio.json").read_text()) if (d / "audio.json").exists() else {"questions": []}
        minutes = sum(a["seconds"] for a in audio["questions"]) / 60
        missing = [q.number for q in qs if q.marks is None]
        lines.append(f"| {d.name} | {paper.source} | {len(qs)} / {paper.stated_questions} | "
                     f"{sum(q.marks or 0 for q in qs)} / {paper.stated_marks} | "
                     f"{', '.join(f'Q{n}' for n in missing) or 'none'} | {sum(bool(q.options) for q in qs)} | "
                     f"{sum(bool(q.vi_lines) for q in qs)} | {len(audio['questions'])} | {minutes:.1f} |")
    return lines


def player_test() -> list[str]:
    """Step 20: the headless browser test (tests/test_player_browser.py); skipped without Playwright and Chrome."""
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", str(ROOT / "tests" / "test_player_browser.py")],
                         capture_output=True, text=True, cwd=ROOT)
    summary = (run.stdout.strip().splitlines() or ["no output"])[-1].strip("= ")
    return ["## Player in a headless browser (step 20)", "",
            "`tests/test_player_browser.py` drives `player.html` in headless Chrome: every key on a small paper "
            "(checking the live-region announcement and which audio file plays), then N through every question of "
            "each built paper, in VI mode and out of it, checking that its number is announced and its audio plays. "
            "It also checks captions, repeat sentence, one option again, flags, done/left, text size and contrast, "
            "voice commands through the test hook, the offline exam bundle, and two spoken commands end to end "
            "(a Bodhan-voiced clip in a fake microphone, Vosk in the page).",
            "", f"Result: **{summary}**"]


def self_consistency(dirs: list[Path]) -> list[str]:
    lines = ["## Self-consistency (step 16)", "",
             "Each paper against its own General Instructions, its audio and its player. A check passes with 0 failures.", ""]
    results = {d.name: paper_checks(d) for d in dirs}
    names = list(next(iter(results.values())))
    lines += ["| Paper | " + " | ".join(names) + " |", "|" + " --- |" * (len(names) + 1)]
    lines += [f"| {p} | " + " | ".join("pass" if not r[c] else f"**{len(r[c])} failed**" for c in names) + " |"
              for p, r in results.items()]
    for p, r in results.items():
        failures = [f"- {c}: {f}" for c, fs in r.items() for f in fs]
        if failures:
            lines += ["", f"### {p}", "", *failures]

    lines += ["", "### Hindi vs English", "",
              "CBSE sets both editions from one paper, so every disagreement is an error in one of them "
              "(the check alone does not say which).", ""]
    by_name = {d.name: d for d in dirs}
    for name in sorted(n for n in by_name if not n.endswith("_hi")):
        twin = by_name.get(name + "_hi")
        if not twin:
            continue
        en, hi = load(by_name[name]), load(twin)
        diffs = twin_checks(en, hi)
        agree = len(en.questions()) - len({d.split(":")[0] for d in diffs})
        lines += [f"**{name}**: {agree}/{len(en.questions())} questions agree on marks, options and VI alternative.", ""]
        lines += [f"- {d}" for d in diffs] + [""]
    return lines


def scheme_marks(pdf: Path) -> dict[int, int]:
    """Question number -> marks from a CBSE marking-scheme PDF, read from the table's edge columns."""
    rows = []  # (page, y down the page, 0 = question number / 1 = marks, text)
    for page_no, page in enumerate(pypdf.PdfReader(pdf).pages):
        width, left = float(page.mediabox.width), {}

        def visit(text, cm, tm, _font, _size, page_no=page_no, width=width, left=left):
            x, y, text = tm[4] * cm[0] + cm[4], tm[5] * cm[3] + cm[5], text.strip()
            if not text or y < 60:  # page footer
                return
            if x < EDGE * width:
                left.setdefault(round(y), []).append((x, text))  # "1", "1", "." -> "11."
            elif x > (1 - EDGE - 0.05) * width and text.isdigit():
                rows.append((page_no, -y + ROW_SLACK, 1, text))

        page.extract_text(visitor_text=visit)
        for y, parts in left.items():
            parts.sort()
            text = parts[0][1]
            for (x0, _), (x1, t) in zip(parts, parts[1:], strict=False):
                if x1 - x0 > 10 or len(t) > 3:
                    break
                text += t
            rows.append((page_no, -y, 0, text))
    rows.sort(key=lambda r: r[:3])

    spans: dict[int, list[int]] = {}
    current = 0
    for _, _, kind, text in rows:
        if kind == 1:
            if current:
                spans[current].append(int(text))
            continue
        m = SCHEME_NUMBER.fullmatch(text)
        # Only the next question starts a row; "1." … "5." are numbered points inside an answer.
        if m and int(m.group(1)) == current + 1 and m.group(2) not in ("B", "ब", "ख"):
            current = int(m.group(1))
            spans[current] = []
    # A total comes first, then any per-part marks ("5 2 2 1"); a case-based row lists only its parts ("1 1 2" = 4).
    # No question is worth more than 5, so any other pattern ("2 2 2 2 5 2") is left unread rather than guessed.
    marks = {}
    for n, v in spans.items():
        if v and v[0] == max(v):
            marks[n] = v[0]
        elif v and sum(v) <= MAX_QUESTION_MARKS:
            marks[n] = sum(v)
    return marks


def scheme_check(dirs: list[Path]) -> list[str]:
    lines = ["## Marking-scheme cross-check (step 17)", "",
             "Marks per question read from CBSE's own marking scheme for the same paper and language, "
             "compared with the parsed paper. Neither side is hand-labelled.", "",
             "| Paper | Scheme rows read | Agree | Disagree | Missing in paper |", "| --- | --- | --- | --- | --- |"]
    details = []
    for d in dirs:
        pdf = SAMPLE_DATA / (d.name.replace("-SQP", "-MS") + ".pdf")
        if not pdf.exists():
            lines.append(f"| {d.name} | no marking scheme | | | |")
            continue
        scheme = scheme_marks(pdf)
        parsed = {q.number: q.marks for q in load(d).questions()}
        agree = [n for n in parsed if parsed[n] is not None and scheme.get(n) == parsed[n]]
        wrong = [n for n in parsed if parsed[n] is not None and n in scheme and scheme[n] != parsed[n]]
        missing = [n for n in parsed if parsed[n] is None]
        lines.append(f"| {d.name} | {len(scheme)}/{len(parsed)} | {len(agree)} | {len(wrong)} | {len(missing)} |")
        notes = [f"- Q{n}: paper {parsed[n]}, scheme {scheme[n]}" for n in wrong]
        notes += [f"- Q{n}: no marks in paper; scheme {scheme.get(n, 'not read')}" for n in missing]
        notes += [f"- Q{n}: not read from the scheme" for n in parsed if n not in scheme]
        if notes:
            details += ["", f"### {d.name}", "", *notes]
    return lines + details


def edit_distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def _spoken(q: structure.Question) -> str:
    # Compare what would be read aloud: LaTeX ("$\\omega$" vs "ω"), table pipes and line breaks don't count.
    spoken = " ".join(verbalise.speakable(x.replace("|", " "), "en")[0] for x in q.lines + q.vi_lines)
    return re.sub(r"\s+", " ", spoken).strip().lower()


def _cached_only(*_a, **_kw):
    raise bodhan.BodhanError("OCR page not in the cache; run `python ocr.py <pdf>` first", 0)


def ocr_check(dirs: list[Path]) -> list[str]:
    lines = ["## OCR vs PDF text layer, English papers (step 18)", "",
             "Each English paper parsed again from its cached indic-ocr output and compared with the parse of the "
             "clean text layer. CER = character edits / characters, on the spoken form of each question (after the "
             "verbaliser, so LaTeX vs Unicode and table pipes don't count), capped at 100% per question. It counts OCR "
             "misreadings and any parsing difference the OCR text causes, such as table cells read in another order.", "",
             "| Paper | Questions found | Marks agree | Overall CER | Median CER | Questions with CER > 5% |",
             "| --- | --- | --- | --- | --- | --- |"]
    details = []
    post, bodhan.post = bodhan.post, _cached_only  # this step never spends credit
    try:
        for d in dirs:
            pdf = SAMPLE_DATA / f"{d.name}.pdf"
            if d.name.endswith("_hi") or not pdf.exists():
                continue
            ocr_lines, _ = structure.ocr_lines(pdf)
            parsed_ocr = structure.parse(ocr_lines, "indic-ocr")
            from_ocr = {q.number: q for q in parsed_ocr.questions()}
            truth = {q.number: q for q in load(d).questions()}
            cer, edits, chars = {}, 0, 0
            for n, q in truth.items():
                ref = _spoken(q)
                # Capped at the question's length: a lost or merged question counts as 100% wrong, not more.
                dist = min(edit_distance(_spoken(from_ocr[n]), ref), len(ref)) if n in from_ocr else len(ref)
                cer[n], edits, chars = dist / max(len(ref), 1), edits + dist, chars + len(ref)
            marks = sum(from_ocr[n].marks == q.marks for n, q in truth.items() if n in from_ocr)
            overall = edits / chars
            high = [n for n in cer if cer[n] > 0.05]
            lines.append(f"| {d.name} | {len(truth.keys() & from_ocr.keys())}/{len(truth)} | {marks}/{len(truth)} | "
                         f"{overall:.1%} | {statistics.median(cer.values()):.1%} | {len(high)} |")
            details += [f"- {d.name}, parser notes on the OCR text: {x}" for x in parsed_ocr.problems if "not found" in x]
            off = [f"Q{n} ({from_ocr[n].marks})" for n, q in truth.items() if n in from_ocr and from_ocr[n].marks != q.marks]
            if off:
                details.append(f"- {d.name}, marks that differ when parsed from OCR: {', '.join(off)}")
            worst = sorted(cer, key=cer.get, reverse=True)[:5]
            details += ["", f"### {d.name}: worst 5", ""]
            details += [f"- Q{n}: CER {cer[n]:.1%}" + ("" if n in from_ocr else " (not found in OCR)")
                        + ("" if n not in from_ocr or from_ocr[n].marks == truth[n].marks
                           else f"; marks {from_ocr[n].marks} from OCR, {truth[n].marks} from text layer")
                        for n in worst]
    finally:
        bodhan.post = post
    return lines + details


def words(text: str, lang: str) -> list[str]:
    text = re.sub(r"\d+(?:\.\d+)?", lambda m: f" {verbalise.number(m.group(), lang)} ", text)  # ASR writes "20"
    text = text.replace("\u093c", "").replace("\u0901", "\u0902").lower()
    return NOT_WORD.sub(" ", text).split()


def transcribe(text: str, lang: str, call_api: bool) -> str | None:
    """Transcript of one cached speech clip; None if it isn't transcribed yet and call_api is off.

    indic-transcribe sometimes answers with one character repeated ("ୄୄୄୄ…"): that is the ASR failing, not the
    voice, so such a clip is retried once and, if it fails again, kept out of WER (see ASR_FAILED)."""
    clip = tts._cache_path(text, lang)
    cached = ASR_CACHE / (clip.stem + ".json")
    entry = json.loads(cached.read_text(encoding="utf-8")) if cached.exists() else None
    if entry and not (ASR_FAILED.search(entry["text"]) and not entry.get("retried") and call_api):
        return entry["text"]
    if not call_api:
        return None
    reply = bodhan.post("TRANSCRIBE", "/v1/audio/transcriptions", data={"model": "indic-transcribe", "language": lang},
                        files={"file": ("clip.wav", clip.read_bytes(), "audio/wav")}).json()
    ASR_CACHE.mkdir(parents=True, exist_ok=True)
    cached.write_text(json.dumps({"sent": text, "text": reply["text"], "retried": entry is not None}, ensure_ascii=False),
                      encoding="utf-8")
    return reply["text"]


def planned(d: Path) -> tuple[str, dict[str, list[str]]]:
    """(lang, {"Q14" / "Q14 (VI)": chunk texts}) exactly as tts.build plans them."""
    spoken = json.loads((d / "speakable.json").read_text(encoding="utf-8"))
    lang = spoken["lang"]
    meta = {q.number: q for q in load(d).questions()}
    files = {}
    for q in spoken["questions"]:
        m = meta[q["number"]]
        first = tts.header(q["number"], m.marks, lang)
        files[f"Q{q['number']}"] = [t for t, _, _ in tts.plan(first, q["lines"], lang, options=bool(m.options))]
        if q["vi_lines"]:
            files[f"Q{q['number']} (VI)"] = [t for t, _, _ in tts.plan(tts.VI_HEADER[lang], q["vi_lines"], lang)]
    return lang, files


def seconds_per_item(cache: Path) -> tuple[float, int]:
    """Observed wall-clock seconds per cached result (all workers, rate-limit waits included), and the sample size.
    Gaps between consecutive writes longer than SESSION_GAP are pauses between runs and are left out."""
    times = sorted(f.stat().st_mtime for f in cache.glob("*") if f.is_file())
    gaps = [b - a for a, b in itertools.pairwise(times) if b - a < SESSION_GAP]
    return (sum(gaps) / len(gaps), len(gaps)) if gaps else (0.0, 0)


def cost_check(dirs: list[Path]) -> list[str]:
    ocr_s, ocr_n = seconds_per_item(ROOT / "outputs" / "cache" / "ocr")
    tts_s, tts_n = seconds_per_item(tts.CACHE)
    asr_s, asr_n = seconds_per_item(ASR_CACHE)
    lines = ["## Cost and time per paper (step 21)", "",
             f"Billed units of one build from scratch, at Bodhan list prices (Dec 3 2026): indic-ocr ₹{PRICE_OCR_PAGE:.2f} "
             f"per page, indic-speak ₹{PRICE_SPEECH_CHAR * 10_000:g} per 10,000 characters, indic-transcribe "
             f"₹{PRICE_TRANSCRIBE_MIN:.2f} per audio minute. English papers use the PDF text layer, so they need no OCR. "
             "indic-transliterate (a dozen short phrases in all, ₹0.20 per 10,000 tokens) rounds to ₹0.00. "
             "Re-running a built paper costs nothing: every page, clip and transcript is cached.", "",
             f"Time is estimated from the throughput seen today: {ocr_s:.1f} s per OCR page ({ocr_n} pages), "
             f"{tts_s:.1f} s per speech clip with {tts.WORKERS} workers ({tts_n} clips, rate-limit waits included), "
             f"{asr_s:.1f} s per transcribed clip ({asr_n} clips).", "",
             "| Paper | OCR pages | Speech clips | Speech characters | Audio (min) | Build cost | Build time "
             "| Round-trip eval cost | Eval time |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    totals = [0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0]
    for d in dirs:
        if not (d / "audio.json").exists():
            continue
        lang, files = planned(d)
        clips = {t for ts in files.values() for t in ts}
        chars = sum(map(len, clips))
        audio_min = sum(q["seconds"] for q in json.loads((d / "audio.json").read_text())["questions"]) / 60
        pages = len(json.loads((d / "pages.json").read_text())) if load(d).source == "indic-ocr" else 0
        build = pages * PRICE_OCR_PAGE + chars * PRICE_SPEECH_CHAR
        build_min = (pages * ocr_s + len(clips) * tts_s) / 60
        # The round trip sends each unique clip once; the clips add up to slightly less than the stitched audio,
        # which also has pauses, so the stitched minutes are an upper bound.
        evalc, eval_min = audio_min * PRICE_TRANSCRIBE_MIN, len(clips) * asr_s / 60
        for i, v in enumerate((pages, len(clips), chars, audio_min, build, build_min, evalc, eval_min)):
            totals[i] += v
        lines.append(f"| {d.name} | {pages} | {len(clips)} | {chars:,} | {audio_min:.1f} | ₹{build:.2f} | "
                     f"{build_min:.0f} min | ₹{evalc:.2f} | {eval_min:.0f} min |")
    p, c, ch, a, b, bm, e, em = totals
    lines.append(f"| **All 4** | {p} | {c} | {ch:,} | {a:.1f} | **₹{b:.2f}** | {bm:.0f} min | ₹{e:.2f} | {em:.0f} min |")
    return lines


def roundtrip_check(dirs: list[Path], call_api: bool = False) -> list[str]:
    lines = ["## Pronunciation round trip: indic-speak → indic-transcribe (step 19)", "",
             "Every speech clip transcribed back and compared with the text sent to indic-speak. WER = word edits / "
             "words sent, after dropping punctuation and writing digits as words (ASR writes \"20\" for \"twenty\"). "
             "It flags clips the voice garbles, and also counts ASR's own errors, so it is an upper bound.", "",
             "| Paper | Clips transcribed | ASR failed (excluded) | Audio sent (min) | Overall WER | Median WER "
             "| Questions with WER > 10% |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    details = []
    for d in dirs:
        if not (d / "audio.json").exists():
            continue
        lang, files = planned(d)
        texts = sorted({t for ts in files.values() for t in ts})
        with ThreadPoolExecutor(tts.WORKERS) as pool:
            got = dict(zip(texts, pool.map(lambda t, lang=lang: transcribe(t, lang, call_api), texts), strict=True))
        seconds = 0.0
        for t in texts:
            if got[t] is not None:
                with wave.open(str(tts._cache_path(t, lang))) as w:
                    seconds += w.getnframes() / w.getframerate()
        failed = {t for t in texts if got[t] is not None and ASR_FAILED.search(got[t])}
        wer, edits, total = {}, 0, 0
        for name, ts in files.items():
            if any(got[t] is None for t in ts):
                continue
            ts = [t for t in ts if t not in failed]
            ref = [w for t in ts for w in words(t, lang)]
            dist = edit_distance([w for t in ts for w in words(got[t], lang)], ref)
            wer[name], edits, total = dist / max(len(ref), 1), edits + dist, total + len(ref)
        done = sum(v is not None for v in got.values())
        if not wer:
            lines.append(f"| {d.name} | {done}/{len(texts)} | | {seconds / 60:.1f} | | | |")
            continue
        lines.append(f"| {d.name} | {done}/{len(texts)} | {len(failed)} | {seconds / 60:.1f} | {edits / total:.1%} | "
                     f"{statistics.median(wer.values()):.1%} | {sum(v > 0.10 for v in wer.values())} |")
        details += ["", f"### {d.name}: worst 5", ""]
        for name in sorted(wer, key=wer.get, reverse=True)[:5]:
            ts = files[name]
            # The clip that differs most, so a listener knows where to look.
            ts = [t for t in ts if t not in failed]
            clip = max(ts, key=lambda t: edit_distance(words(got[t], lang), words(t, lang)) / max(len(words(t, lang)), 1))
            details += [f"- {name}: WER {wer[name]:.1%}", f"  - sent: {clip}", f"  - heard: {got[clip]}"]
    return lines + details


NOISE_SNR_DB = 10


def _with_noise(audio: bytes, snr_db: float, seed: int) -> bytes:
    """The same clip with white noise mixed in at `snr_db` (seeded, so every run hears the same noise)."""
    with wave.open(io.BytesIO(audio)) as w:
        params, samples = w.getparams(), array.array("h", w.readframes(w.getnframes()))
    rms = (sum(x * x for x in samples) / max(len(samples), 1)) ** 0.5
    rng, sigma = random.Random(seed), rms / 10 ** (snr_db / 20)
    noisy = array.array("h", (max(-32768, min(32767, int(x + rng.gauss(0, sigma)))) for x in samples))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams(params)
        w.writeframes(noisy.tobytes())
    return buf.getvalue()


def voice_check(dirs: list[Path], call_api: bool) -> list[str]:
    head = ["## Voice commands (offline recogniser)", ""]
    try:
        from vosk import KaldiRecognizer, Model, SetLogLevel
    except ImportError:
        return [*head, "Skipped: `pip install vosk==0.3.44` (test only) to run this check."]
    if not all((voice.VOICE_DIR / f"{m}.tar.gz").exists() for m in voice.MODEL.values()):
        return [*head, "Skipped: run `python voice.py fetch` first."]
    SetLogLevel(-1)

    def recognise(model, grammar: str, audio: bytes) -> str:
        with wave.open(io.BytesIO(audio)) as w:
            rate, frames = w.getframerate(), w.readframes(w.getnframes())
        rec = KaldiRecognizer(model, rate, grammar)
        rec.AcceptWaveform(frames + b"\0" * rate * 2)  # a second of silence, as when the student lets go of C
        return json.loads(rec.FinalResult())["text"]

    lines = [*head, "Each command phrase is voiced by indic-speak (voice " + tts.VOICE + ") and recognised by the Vosk "
             "model the player loads, limited to the command list, then matched with `voice.match` (the player's rule). "
             f"Noisy: the same clip with white noise at {NOISE_SNR_DB} dB SNR. “Question N” goes up to the paper's last "
             "question, as in the player. False triggers: question sentences from the built papers (already voiced, so "
             "free) read into the same recogniser while C is held; a match presses a key. An option line that starts with "
             "its own command (“Option A: …” heard as “option a”) is not counted: that key is the right one.",
             "", "| Language | Model | Commands | Right (clean) | Right (noisy) | False triggers |", "| --- | --- | --- | --- | --- | --- |"]
    misses = []
    for lang, name in voice.MODEL.items():
        folder = voice.VOICE_DIR / name
        if not folder.exists():
            with tarfile.open(voice.VOICE_DIR / f"{name}.tar.gz") as t:
                t.extractall(voice.VOICE_DIR, filter="data")
        papers = [d for d in dirs if json.loads((d / "paper.json").read_text(encoding="utf-8"))["lang"] == lang]
        last = max(q.number for d in papers for q in load(d).questions())  # the player lists up to its paper's last
        model, table = Model(str(folder)), voice.commands(lang, last)
        grammar = json.dumps([*table, "[unk]"], ensure_ascii=False)
        phrases = [t for t in table if call_api or tts._cache_path(t, lang).exists()]
        if call_api:
            with ThreadPoolExecutor(tts.WORKERS) as pool:
                list(pool.map(tts.synth, phrases, [lang] * len(phrases)))
        right = {"clean": 0, "noisy": 0}
        for i, phrase in enumerate(phrases):
            clip = tts.synth(phrase, lang)
            for kind, audio in (("clean", clip), ("noisy", _with_noise(clip, NOISE_SNR_DB, i))):
                got = recognise(model, grammar, audio)
                if voice.match(got, table) == table[phrase]:
                    right[kind] += 1
                else:
                    misses.append(f"- {lang}, {kind}: said “{phrase}”, heard “{got}”")
        sentences = [t for d in papers for texts in planned(d)[1].values() for t in texts[1:] if tts._cache_path(t, lang).exists()]
        heard = [(t, recognise(model, grammar, tts.synth(t, lang))) for t in sentences]
        # An option line read aloud ("Option A: …") starts with a real command; acting on it is right, not a false trigger.
        triggered = [(t, got) for t, got in heard if (keys := voice.match(got, table))
                     and not any(t.lower().startswith(said) and k == keys for said, k in table.items())]
        misses += [f"- {lang}, false trigger: “{t[:60]}” heard as “{got}”" for t, got in triggered]
        n = len(phrases)
        lines.append(f"| {lang} | {name} | {n} of {len(table)} voiced | {right['clean']}/{n} ({right['clean'] / max(n, 1):.0%}) "
                     f"| {right['noisy']}/{n} ({right['noisy'] / max(n, 1):.0%}) | {len(triggered)}/{len(sentences)} |")
    lines += ["", "Misses:" if misses else "No misses.", *sorted(misses, key=lambda m: ("false" in m, "noisy" in m))[:50]]
    lines += ["", "Limits: one synthetic voice, not students' voices; white noise, not a classroom. A test with students is the "
              "step this cannot replace."]
    return lines


def main() -> int:
    dirs = sorted(d for d in OUTPUTS.iterdir() if (d / "paper.json").exists())
    if not dirs:
        print("No built papers in outputs/. Run: python main.py build sample_data/*.pdf")
        return 1
    lines = ["# Evaluation results", "",
             "Written by `python eval/run_eval.py` from what `main.py build` produced; no hand labels, no listening."]
    for section in (papers_table, self_consistency, scheme_check, ocr_check):
        lines += ["", *section(dirs)]
    lines += ["", *roundtrip_check(dirs, call_api="--asr" in sys.argv)]
    lines += ["", *voice_check(dirs, call_api="--voice" in sys.argv)]
    lines += ["", *player_test()]
    lines += ["", *cost_check(dirs)]
    RESULTS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(RESULTS.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
