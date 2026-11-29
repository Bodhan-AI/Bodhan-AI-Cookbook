# Translation and Speech Quality Harness

A Python CLI that checks Indic translations and speech for quality errors.
It reports findings with evidence, compares runs, and measures detection
against labeled examples.

## Demo video

[Watch the Bodhan Eval walkthrough](https://drive.google.com/file/d/1UHJw2bQPqE1AstgbyvnsBhp8G4BD1Jp8/view?usp=sharing)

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

## Speech evaluation workflow

This example follows generated Hindi audio with transcription enabled.
The harness compares the transcript with the expected speech text and
records word error rate (WER), aligned differences, and applicable flags.

```mermaid
flowchart TD
    A["English source text"] --> B["Indic-Translate"]
    B --> C["Hindi translation"]
    C --> D["Indic-Speak"]
    D --> E["WAV audio file"]
    E --> F["Indic-Transcribe"]
    F --> G["Transcript"]
    C --> H["Compare expected text and transcript"]
    G --> H
    H --> I["Calculate WER and align differences"]
    I --> J{"Omission or adjacent repetition of at least two words?"}
    J -->|Yes| N["Flag a major omission or repetition with a text span"]
    J -->|No| O["Keep differences as alignment evidence"]
    N --> Q["Quality evidence and item report"]
    O --> Q

    classDef decision fill:#fef3c7,stroke:#a16207,color:#422006
    classDef flagged fill:#fee2e2,stroke:#b91c1c,color:#450a0a
    classDef evidence fill:#ffedd5,stroke:#c2410c,color:#431407
    classDef report fill:#dbeafe,stroke:#1d4ed8,color:#172554
    class J decision
    class N flagged
    class O evidence
    class Q report
```

A transcript difference can come from the audio or from transcription.
Substitutions appear in the alignment evidence.

## Check tiers and when they run

| Tier | Checks | When they run |
| --- | --- | --- |
| 1 · Local checks | Number and unit preservation, supported script checks, glossary terms, Markdown fences and tables, LaTeX delimiters, chrF++, WAV duration, digital silence, and clipping. | On available inputs. chrF++ requires a reference and glossary checks require a supplied glossary. No model calls are needed for this tier. |
| 2 · Bodhan round trips | English back-translation and speech transcription. The speech check records WER and aligned word differences, with text spans for qualifying omissions and adjacent repetitions. | Back-translation runs on available translations when enabled. Transcription runs on available WAVs over 0 and at most 30 seconds when enabled. Scoring also requires usable expected text. |
| 3 · Semantic judge | A read-only comparison of source and translation with optional reference and back-translation. | Runs on available translations when enabled. Accepted findings are added to local findings. |

Generation is a separate step. `--generate` fills in missing translations and uses `speech_text` or the available translation to synthesize a WAV when no audio path was supplied. A supplied audio path is used as-is for evaluation. Model-backed steps look in a file cache under `.cache/bodhan_eval/` before requesting budget for a live call. Requests run sequentially. Translation spaces requests at least five seconds apart and retries rate limits. Speech, transcription, and judging use the shared transient-error retry helper with up to three attempts and bounded waits.

### Where the LLM is used

The [translation judge](src/bodhan_eval/judge.py) uses the [written rubric](src/bodhan_eval/judge_rubric.md) to catch issues such as missing details, added facts, mistranslations, and term changes. It reads the supplied Indic text and returns structured findings in English. The harness validates the category, severity, target field, and character offsets. It counts rejected findings in the item report. For example, the judge flagged a missing “on Saturday” and pointed to the corresponding span in the English source. The separate error injector creates labeled edits programmatically.

### Hosted Bodhan models

The translation, synthesis, and recognition clients use `https://api.bodhan.ai`.

| Model | Endpoint and implementation details |
| --- | --- |
| Indic-Translate | Tries `/translate` and falls back to `/v1/chat/completions` on HTTP 404. Used for English-to-Indic translation and English back-translation. Detected truncation is reported as a request error. |
| Indic-Speak | `/v1/audio/speech`, using the configured language and the `Kavya` voice in the client. The response is checked for a WAV header. |
| Indic-Transcribe | `/v1/audio/transcriptions`, sending the WAV and language. Clips beyond the CLI's duration limit are skipped for transcription. |

## Additional reproducible results

The [sample summary](docs/sample_report/summary.md) and [calibration report](docs/sample_report/calibration.json) cover the 105-row demo and its eight labeled rows. A separate [controlled fixture set](data/stage4_fixtures.jsonl) exercises multiple local error categories. On that ten-row run, all five seeded errors were detected, all five labeled spans overlapped, and zero of five clean controls were flagged.

| Fixture category | Detected | Precision | Recall |
| --- | ---: | ---: | ---: |
| Format | 2/2 | 100% | 100% |
| Number or unit | 1/1 | 100% | 100% |
| Wrong language or script | 1/1 | 100% | 100% |
| Entity | 1/1 | 100% | 100% |

These are small controlled fixtures. The clean controls are synthetic. The demo's five reviewed clean translations and the separate held-out silence clips were scored in their own runs.

```bash
python -m bodhan_eval \
  --dataset data/stage4_fixtures.jsonl \
  --langs hi,ta,bn \
  --out outputs/readme_fixtures \
  --no-judge --no-back-translate --no-transcribe \
  --max-cost-inr 0
```

The fixture labels are inline. Open `outputs/readme_fixtures/calibration.json` for the result.

### Measured cost and runtime

| Run | Rows | Observed runtime | Estimated reservation |
| --- | ---: | --- | ---: |
| Bundled offline translation demo | 105 | 0.83–0.91 s across three local CLI runs | ₹0 |
| Hosted generation, back-translation, and transcription with cache reuse | 102 | No recorded timing for this run | ₹4.06 total, about ₹3.98 per 100 rows |

The offline timings include process startup on one Windows environment. The hosted figure comes from the run's budget report under a ₹15 cap. It varies with cache coverage, output lengths, audio durations, and retries. Judging was disabled. The hosted runtime target and a cold-cache cost per 100 items still need a representative timed run.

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
