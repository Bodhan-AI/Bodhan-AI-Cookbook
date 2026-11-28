# Translation and Speech Quality Harness

A Python CLI that checks Indic translations and speech for quality errors.
It reports findings with evidence, compares runs, and measures detection
against labeled examples.

## Setup

From the Cookbook root in Git Bash on Windows:

```bash
cd examples/translation_speech_quality_harness
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt -e .
```

## Run

Run the bundled text demo without API keys:

```bash
./.venv/Scripts/python.exe -m bodhan_eval \
  --dataset data/demo.jsonl \
  --langs hi,ta,bn \
  --out outputs/demo_text_reviewed \
  --no-judge --no-back-translate --no-transcribe \
  --max-cost-inr 0 \
  --calibration data/demo_labels.jsonl
```

Open `outputs/demo_text_reviewed/summary.md` for the overview,
`items.jsonl` for individual findings, and `calibration.json` for
metrics on the labeled subset.

## Example results

The demo contains 105 rows across Hindi, Tamil, and Bengali. On the
8 labeled rows, the local text checks detected all 3 injected number
errors, overlapped all 3 labeled spans, and flagged none of the
5 reviewed clean translations.

In a separate live evaluation on the 8 labeled rows, Gemini 3.8 Flash
completed all 8 judgments. Its findings alone detected all 3 injected
number errors, overlapped all 3 labeled spans, and flagged none of the
5 reviewed clean translations. These results are from a small labeled subset.


## Architecture

```mermaid
flowchart TD
    DATA["JSONL dataset"] --> CLI["Evaluation CLI"]
    CLI --> TEXT["Translation checks and judge"]
    CLI --> AUDIO["Audio checks and transcript comparison"]
    TEXT --> REPORT["Report files"]
    AUDIO --> REPORT
    TEXT --> CACHE["Model cache and budget guard"]
    AUDIO --> CACHE
    CACHE --> MODELS["Bodhan APIs and configured LLM"]
    LABELS["Labels and optional baseline"] --> REPORT
```

## Execution flow

```mermaid
flowchart TD
    READ["Validate row and filter by language"] --> GEN{"Output missing and generate enabled?"}
    GEN -- Yes --> FILL["Generate missing translation or audio"]
    GEN -- No --> CHECK["Run applicable local checks"]
    FILL --> CHECK
    CHECK --> MODEL{"Applicable model check enabled?"}
    MODEL -- Yes --> CALL["Reuse cache or reserve budget and call model"]
    MODEL -- No --> WRITE["Write item findings and evidence"]
    CALL --> WRITE
    WRITE --> SUM["Summarize, calibrate, and compare baseline"]
```

## Calibration

`calibration.json` reports precision and recall by error category,
span overlap, and the false-alarm rate on labeled clean rows.

### Silence threshold

The tuning clips suggested lowering the minimum digital silence
duration from 1.00 s to 0.35 s. On a fresh set from different source
sentences, 0.35 s detected 3 of 4 disruptive gaps, compared with 1 of 4
at 1.00 s. Neither threshold flagged any of the 6 clean clips.
Two uncertain clips were excluded.

We adopted 0.35 s. The new threshold missed one disruptive gap with
0.22 s of measured digital silence. The clipping and speech-content
thresholds remain provisional.

### Judge consistency

Two independent uncached calls agreed on the category and severity
verdicts for both smoke examples (2/2). The sample is too small to
determine whether the judge meets the 90% agreement target.

## Limitations

- The demo metrics cover a small labeled subset. The full set contains
  many unlabeled rows.
- Speech omissions and repetitions inferred from a transcript can come
  from the audio or from transcription errors.
- chrF++ measures text overlap. Valid paraphrases can score lower than
  exact matches.
- The budget report shows estimated reservations. Cached responses add
  no reservation.

## Tests

```bash
./.venv/Scripts/python.exe -m unittest discover -s tests -v
```
