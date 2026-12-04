# Bodhan Translation and Speech Quality Harness

`python -m bodhan_eval` finds and explains quality problems in Bodhan Indic-Translate and Indic-Speak output
(omission, addition, mistranslation, wrong term, number errors, wrong script, broken Markdown/LaTeX, and speech
truncation, repetition and garbling) and writes a deterministic, cacheable report. Only Bodhan models translate,
synthesise and transcribe; an LLM judge reads English and never writes Indic text; no learned quality-estimation
model is used.

- Design, diagrams, checks, judge rubric, calibration: [DESIGN.md](DESIGN.md) · decisions: [DECISIONS.md](DECISIONS.md)
- Offline sample report (no keys, zero cost): [sample_report/](sample_report/summary.md)
- Live sample report (round trip + judge, held-out metrics): [sample_report_live/](sample_report_live/summary.md)
- Demo video (5 min or less): DEMO_VIDEO_URL

## What it checks

| Check | Cost tier | Finds |
|---|---|---|
| numbers, script/language, format skeleton, length outlier | 0 (free) | wrong or missing numbers, untranslated text, broken Markdown/LaTeX/tables, length outliers |
| round trip | 1 (Indic-Translate) | omissions, additions, mistranslation, by back-translating and aligning sentences |
| speech acoustic and ASR | 0 and 2 (Indic-Speak, Indic-Transcribe) | silence, clipping, repetition, truncation, garbling |
| LLM judge | 3 (your LLM) | fluent term and mistranslation errors; confirms candidates with a blind and a confirmation pass |

Languages: Hindi, Tamil and Bengali are measured; every language in Bodhan's Indic-Translate/Indic-Speak
rules (22 plus English) is in the language table. A well-formed language code that is not in the table is
processed by the script-independent checks instead of being rejected.

## Setup

Python 3.11 or newer. From the repository root (macOS/Linux):

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r examples/translation_speech_quality_harness/requirements.txt \
  -r examples/translation_speech_quality_harness/requirements-dev.txt
python -m pip install -e examples/translation_speech_quality_harness
```

On Windows PowerShell:

```powershell
$env:PYTHONUTF8="1"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r examples\translation_speech_quality_harness\requirements.txt `
  -r examples\translation_speech_quality_harness\requirements-dev.txt
python -m pip install -e .\examples\translation_speech_quality_harness
```

Keys go in a `.env` file in the directory you run from (it is git-ignored; never commit it). Copy
`.env.example` and fill in the values you have:

| Variable | Used for |
|---|---|
| `BODHAN_TRANSLATE_KEY` | round trip and `--generate` (Indic-Translate) |
| `BODHAN_SPEAK_KEY` | sampled speech synthesis (Indic-Speak) |
| `BODHAN_TRANSCRIBE_KEY` | back-transcription (Indic-Transcribe) |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | the judge; any OpenAI-compatible chat endpoint, for example Google's Gemini endpoint with a free-tier model (tested with `gemini-3.5-flash-lite`) |

A missing key never aborts a run: the affected stage is marked unavailable and the report says so. With no keys
at all the free checks still run. `ffmpeg` is needed for non-WAV audio; without it speech checks are skipped
with a reason.

## Run

Offline, no keys, zero cost (this regenerates `sample_report/` byte for byte):

```bash
python -m bodhan_eval --dataset examples/translation_speech_quality_harness/data/demo.jsonl --langs hi,ta,bn \
  --out report --calibration examples/translation_speech_quality_harness/data/demo.jsonl \
  --no-judge --no-speech --no-roundtrip --max-cost-inr 0
```

Full run (round trip and judge; add `--no-speech` until your Speak and Transcribe keys work):

```bash
python -m bodhan_eval --dataset examples/translation_speech_quality_harness/data/demo.jsonl --langs hi,ta,bn \
  --out report --calibration examples/translation_speech_quality_harness/data/demo.jsonl \
  --max-cost-inr 50 --no-speech
```

Run it again and the report is byte-identical at zero cost, because every Bodhan and judge response is cached by
exact input (`--cache-dir`, default `.cache`). Useful flags: `--generate` (translate rows that have none),
`--baseline` and `--fail-on-regression` (diff two runs), `--speech-sample`, `--concurrency` (default 4, round trip
and speech), `--judge-concurrency` (default 2; free-tier LLM quotas throttle higher), `--judge-sweep-limit`,
`--judge-consistency-n`, `--refresh-judge-consistency`, `--no-speech`, `--no-judge`, `--no-roundtrip`.

Output in `--out`: `summary.md` and `summary.json` (Targets table first), `items.jsonl` (every flag with evidence,
span and the decisions taken), `calibration.json`, `diff.md` with `--baseline`, `run_meta.json` (timings, kept
apart so the other files stay deterministic).

## Tests

```bash
cd examples/translation_speech_quality_harness
python -m ruff check . && python -m pytest tests -q
```

Tests are hermetic: they blank every API key and use mocks. From the repository root, `make check` runs the
Cookbook validator.

## Results

Held-out test split, `gemini-3.5-flash-lite` judge, 136-item demo dataset (hi 65, ta 38, bn 33). The full table
and per-category, per-language intervals are in [sample_report_live/summary.md](sample_report_live/summary.md).

| Annotator | Target | Required | Measured | Support |
|---|---|---|---:|---:|
| injector | Recall on seeded errors | >= 80% | **74.2% (missed)** | 31 |
| injector | Clean items flagged | <= 10% | 3.2% (met) | 31 |
| injector | Localization (span overlap) | >= 70% | 100% (met) | 23 |
| injector | Category correct | >= 70% | 78.3% (met) | 23 |
| self (hand labels) | Recall on seeded errors | >= 80% | **27.3% (missed)** | 11 |
| - | Judge consistency | >= 90% | 93.3% (met) | 30 |

Per category (injector, held-out): addition 5/5, format 6/6, language 6/6, number 3/3, omission 3/3, but
**term 0/5 and mistranslation 0/3**. Fluent terminology and meaning errors are the weak spot; see DESIGN.md.
Samples are small (31 injected, 11 hand-labelled), so read the Wilson intervals, not the point values.

### Prepare human labels

Create an 80-row review queue from licensed IN22 clean-pool rows:

```powershell
python examples\translation_speech_quality_harness\scripts\prepare_label_queue.py `
  --dataset examples\translation_speech_quality_harness\data\in22_gen.jsonl `
  --out examples\translation_speech_quality_harness\.cache\label_queue.csv
```

Open the CSV, fill `reviewed_clean`, `type`, `severity`, and text span columns
for reviewed items, then ingest it:

```powershell
python examples\translation_speech_quality_harness\scripts\ingest_labels.py `
  --csv examples\translation_speech_quality_harness\.cache\label_queue.csv `
  --out examples\translation_speech_quality_harness\data\labels_self.jsonl
```

Every ingested row is tagged `annotator:"self"` and clean rows remain negative
examples for calibration. The queue is an aid for human review, not generated
machine labels.

For calibration, run predictions on the same `(id, lang)` items as the labels.
For example, to evaluate the labeled file without model calls:

```powershell
python -m bodhan_eval `
  --dataset examples\translation_speech_quality_harness\data\labels_self.jsonl `
  --langs hi,ta,bn `
  --out examples\translation_speech_quality_harness\.cache\label_calibration `
  --calibration examples\translation_speech_quality_harness\data\labels_self.jsonl `
  --no-speech --no-judge --max-cost-inr 0
```

Calibration labels may be the dataset itself or a labels-only file (`id`, `lang`, `labels`). Labels whose
`(id, lang)` pair is absent from the run are ignored with a warning recorded in `calibration.json`.
`--span-ref auto|translation|source` chooses which span a label is matched against (default `auto`:
whichever of the flag's translation and source spans overlaps the label best).

The Bodhan Translate client uses Bodhan's OpenAI-compatible `/v1/chat/completions` transport, with `indic-translate`, the target language, and `max_output_tokens`; it maps the response's `finish_reason` to the truncation signal. Verify provider routes against the current [Bodhan API reference](https://api.bodhan.ai/api-docs/).

### Acquire public evaluation rows

The Windows PowerShell instructions for accepting Hugging Face access terms and importing licensed IN22-Gen or IN22-Conv text are in [data/README.md](data/README.md). Start with `--dry-run`; imports use the reference translations as clean text and make no Bodhan calls. They are not blind or model-output evaluations.

Each run prints one ASCII-only stdout line with item count, coverage, flags, cost, and runtime. With `--baseline`, the diff reports paired flag-rate confidence intervals; `--fail-on-regression` exits with status 2 when the 95% paired-bootstrap interval indicates a flag-rate increase.

Docker:

```powershell
docker build -f examples/translation_speech_quality_harness/Dockerfile -t bodhan-eval .
docker run --rm -v "${PWD}:/work" bodhan-eval --dataset /work/data/demo.jsonl --langs hi --out /work/report
```

Ffmpeg is required for non-WAV inputs and speech conversion. If it is absent, speech checks are skipped with an actionable reason.

## Data

`data/demo.jsonl` has 136 items (hi 65, ta 38, bn 33): 56 clean IN22-Gen reference rows, 56 corrupted copies
(one programmatic error per row across omission, addition, mistranslation, number, term, format and language;
annotator `injector`) and 24 rows carrying hand labels (annotator `self`). Rebuild it with
`python scripts/build_injected_demo.py --input data/labels_self.jsonl --out data/demo.jsonl`. Indic text is only
ever re-used from real translations; the injector authors none.

## Cost and runtime

Measured on the demo dataset with the live round trip and judge: round trip 136 items cost INR 0.69 (about
INR 0.51 per 100 items); the judge ran on a free-tier LLM at no cost. Wall time is dominated by the free-tier judge
rate limit, not by Bodhan. Speech is capped at `--speech-sample` items (default 30) whatever the dataset size; at
about 156 characters per translation that is roughly INR 3.3 per run for 30 samples (synthesis INR 6 per 10k
characters, transcription INR 0.10 per minute, assuming about 10 s of audio per sample). **This speech figure is an
estimate from the published prices; speech has not been run live.**

## Known limitations

See "Known limitations" in [DESIGN.md](DESIGN.md): recall is below target on term and mistranslation errors, the
hand-label sample is small, speech checks have not been exercised against live Indic-Speak/Transcribe, and the
200-items-times-three-languages-with-speech runtime is not measured.
