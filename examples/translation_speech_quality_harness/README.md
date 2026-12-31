# Bodhan Eval — Translation and Speech Quality Harness

Bodhan Eval evaluates Indic-Translate text and Indic-Speak audio from a JSONL dataset of English source texts. It checks supplied translations and WAV files or generates missing outputs with Bodhan models. It records error evidence, summarizes findings by language and category, and compares flag categories between runs.

[Watch the demo walkthrough](https://drive.google.com/file/d/1UHJw2bQPqE1AstgbyvnsBhp8G4BD1Jp8/view?usp=sharing) · [Sample summary](docs/sample_report/summary.md) · [Sample findings](docs/sample_report/items.jsonl) · [Sample calibration](docs/sample_report/calibration.json)

## Quick start

Use Python 3.10 or newer. From the Cookbook root in Git Bash on Windows:

```bash
cd examples/translation_speech_quality_harness
python -m venv .venv
source .venv/Scripts/activate
python -m pip install -r requirements.txt -e .
```

On Linux or macOS, activate with `source .venv/bin/activate`. The hosted workflow uses Python's WAV support and requires no GPU or ffmpeg.

Run the bundled translation demo offline:

```bash
python -m bodhan_eval \
  --dataset data/demo.jsonl \
  --langs hi,ta,bn \
  --out outputs/demo_text_reviewed \
  --no-judge --no-back-translate --no-transcribe \
  --max-cost-inr 0 \
  --calibration data/demo_labels.jsonl
```

Open `outputs/demo_text_reviewed/summary.md` first. Use `items.jsonl` to inspect evidence and `calibration.json` to compare findings with labels. The bundled sample report linked above is an earlier snapshot. For baseline comparisons, regenerate a baseline with the current CLI so the check coverage matches.

## Architecture and execution flow

The diagram follows one item from dataset to report. Dashed arrows show shared model-request handling and optional reporting inputs.

```mermaid
flowchart TD
    INPUT["JSONL dataset"] --> READ["Validate rows and filter languages"]
    READ --> TG{"Translation missing and generation enabled?"}
    TG -->|Yes| TRANSLATE["Generate with Indic-Translate"]
    TG -->|No| TEXT["Check available text and score supplied reference"]
    TRANSLATE --> TEXT
    TEXT --> JUDGE["Optional Indic-Translate round trip and LLM judge"]
    JUDGE --> AG{"WAV missing and generation enabled with usable text?"}
    AG -->|Yes| SPEAK["Generate WAV with Indic-Speak"]
    AG -->|No| AUDIO["Check available WAV duration, silence, and clipping"]
    SPEAK --> AUDIO
    AUDIO --> STT{"Transcription enabled and WAV eligible?"}
    STT -->|Yes| ALIGN["Run Indic-Transcribe, compute WER, and align differences"]
    STT -->|No| ITEM["Write item checks, findings, and evidence"]
    ALIGN --> ITEM
    ITEM --> REPORT["Summarize, calibrate, and compare baseline"]
    LABELS["Optional labels and baseline"] -.-> REPORT
    TRANSLATE -.-> MODELS["Shared cache, budget guard, and bounded retries"]
    JUDGE -.-> MODELS
    SPEAK -.-> MODELS
    ALIGN -.-> MODELS
```

Malformed rows and rows with missing required fields are skipped and counted. Unavailable outputs and individual model failures can leave partial evidence for a row. Local and model-based checks use the artifacts available to them.

## What the harness checks

| Check | How it works | Evidence |
| --- | --- | --- |
| Numbers and units | Compare values in source and translation, with support for Indic digits and common clock formats. | Missing or unexpected quantities and changed units. |
| Terms and script | Check supplied glossary terms and expected scripts for languages with configured script checks. | Missing terms and unexpected script spans. |
| Formatting | Check Markdown fences and tables and LaTeX delimiters. | Structural differences and text spans. |
| Reference scoring | Calculate chrF++ when a candidate and reference are available. | A text-overlap score. Valid paraphrases can score lower. |
| Back-translation | Translate the candidate back to English with Indic-Translate. | Supporting text for the judge and reviewer. |
| LLM judge | Compare source and translation with the written rubric and available supporting text. | Category, severity, field, span, and an explanation. |
| Local WAV checks | Measure duration and detect digital silence and clipping. | Audio flags with time ranges in seconds. |
| Speech alignment | Compare an Indic-Transcribe transcript with `speech_text`, falling back to the translation. | WER, aligned differences, and major flags for qualifying omissions or adjacent repetitions of at least two words. |

Accepted judge findings are added to the local findings. The [judge rubric](src/bodhan_eval/judge_rubric.md) covers omission, addition, mistranslation, number and unit, entity, formatting, and wrong language or script. The judge reads the supplied text and returns findings in English. The CLI validates the returned categories, severity, and span bounds before including the findings.

Text spans use zero-based character offsets and an exclusive end. The `field` identifies the text to inspect. A missing source phrase points to `source`. A spoken omission points to `expected_speech_text`, while an audio flag uses seconds.

## Run on your own data

Use one UTF-8 JSON object per line. Only `id`, `source`, and `lang` are required.

```json
{"id":"science-001","source":"Water boils at 100 degrees Celsius at sea level.","lang":"hi"}
```

| Optional field | Purpose |
| --- | --- |
| `translation` | Existing system translation. |
| `reference` | Reference translation for chrF++ and judging. |
| `audio` | WAV path. Relative paths are resolved from the dataset directory. |
| `speech_text` | Exact script expected in the audio. The translation is the fallback. |
| `glossary` | Mapping of source terms to expected target-language terms. |
| `labels` | Inline calibration annotations. Use an empty list for a reviewed clean item. |

Use [`.env.example`](.env.example) as the configuration template. Export credentials in the shell running the CLI or source a private, shell-compatible environment file. Keep credentials and generated audio out of Git.

| Configuration | Used for |
| --- | --- |
| `BODHAN_TRANSLATE_KEY` | Hosted Indic-Translate for forward and back-translation. |
| `BODHAN_SPEAK_KEY` | Hosted Indic-Speak for WAV generation. |
| `BODHAN_TRANSCRIBE_KEY` | Hosted Indic-Transcribe for recognition. |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | OpenAI-compatible judge. Gemini 3.8 Flash was used in the demo evaluation. |

After exporting credentials, generate and score one English-only input:

```bash
mkdir -p outputs
printf '%s\n' '{"id":"science-001","source":"Water boils at 100 degrees Celsius at sea level.","lang":"hi"}' > outputs/source_only.jsonl

python -m bodhan_eval \
  --dataset outputs/source_only.jsonl \
  --langs hi \
  --out outputs/generated \
  --generate --back-translate --transcribe --judge \
  --max-cost-inr 1
```

`--generate` fills missing outputs. Back-translation, transcription, and judging are enabled by default and can be disabled separately. `--langs` accepts comma-separated language codes. A source-only Kannada smoke case exercised generation, the judge, and speech evaluation outside the three demo languages. Transcription runs on eligible clips up to 30 seconds.

## Reports and baseline comparison

| File | What it tells you |
| --- | --- |
| `summary.md` | Run totals and counts by language and category. |
| `summary.json` | Machine-readable counts and budget statistics. |
| `items.jsonl` | Checks run, scores, exact evidence, and per-item errors or skip reasons. |
| `calibration.json` | Per-category precision and recall, span overlap, and false alarms on reviewed clean items, when labels are available. |
| `diff.md` | New and cleared flag categories when `--baseline` is supplied. |

To compare two offline runs, repeat the quick-start command with the same inputs and checks, a new `--out` directory, and `--baseline outputs/demo_text_reviewed`. The baseline links rows by `(id, lang)` and compares categories on rows with matching check coverage. In a saved regression comparison, the `number` finding cleared for `demo-016-bn` after the clock check recognized `09:30` and `৯:৩০` as the same time.

## Error injection and calibration

The programmatic injector changes eligible translations and labels the modified spans. It supports `--kind number` or `--kind format`.

```bash
mkdir -p outputs
python -m bodhan_eval.inject_errors \
  --input data/demo.jsonl \
  --output outputs/injected_numbers.jsonl \
  --kind number
```

Evaluate the output JSONL with the offline flags from the quick start. The CLI reads inline labels automatically. You can also supply labels with `--calibration path/to/labels.jsonl`. The [demo labels](data/demo_labels.jsonl) identify injected annotations and human-reviewed clean rows through `label_origin`. Localization measures span overlap for detected categories with valid labeled spans.

## Results

The offline demo evaluated **105 rows**, 35 each in Hindi, Tamil, and Bengali, with zero invalid or skipped rows. Three rows were flagged, one per language. The labeled subset contains three injected number errors and five human-reviewed clean translations.

| Metric | Assignment target | Observed result | Scope |
| --- | ---: | ---: | --- |
| Detection recall | ≥80% | **100% (3/3)** | Injected number errors. Number precision was also 100% (3/3). |
| False alarms | ≤10% | **0% (0/5)** | Human-reviewed clean translations. |
| Localization | ≥70% | **100% (3/3)** | Detected number errors with overlapping evidence spans. |
| Category accuracy | ≥70% | **100% (3/3)** | Manual tally on the injected number errors. |
| Judge consistency | ≥90% | **100% (2/2)** | Category and severity agreement on two examples across uncached runs. |

A separate live judge run completed all eight labeled cases. Its findings detected all three number errors with overlapping spans and flagged none of the five reviewed clean rows. These samples are too small to establish performance across error types or languages.

### Held-out silence calibration

Listening labels on tuning clips informed the move from 1.00 s to 0.35 s. Fresh clips came from different source sentences. Two uncertain clips were excluded.

| Metric | Original 1.00 s | Calibrated 0.35 s |
| --- | ---: | ---: |
| Disruptive gaps detected | 1/4 | **3/4** |
| Reviewed clean clips flagged | 0/6 | **0/6** |

The updated detector missed a disruptive gap with 0.22 s of measured digital silence. Clipping and speech-content thresholds remain provisional.

## Cost, retries, and replay

The 105-row offline demo made zero live calls. A separate 102-row hosted run with generation, back-translation, and transcription reused cached outputs and reserved an estimated ₹4.06 under a ₹15 cap. Judging was disabled for that run. The assignment's 200-item cold-cache runtime target has yet to be measured.

Requests are sequential. The harness checks the file cache first and uses bounded retries with backoff for live requests. `--max-cost-inr 0` allows cached results and blocks live requests. Use `--judge-estimate-inr` to budget for uncached judge calls. With a positive cap and no judge estimate, those calls may proceed and are counted as unpriced. Budget counters can differ between the initial and cached runs.

## Limitations and next steps

- Expand the labeled benchmark across languages and error types. Report performance by category on unseen source groups and repeat the judge agreement test on a larger sample.
- Listen to flagged speech to distinguish synthesis errors from transcription differences. WER counts changes such as a digit rendered as a spoken word. Substitutions appear in the alignment evidence.
- The baseline compares category presence. Changes to severity or spans within the same category require inspecting the item evidence.
- Measure runtime and cost on a timed cold-cache run with representative speech inputs.

## Tests

```bash
python -m unittest discover -s tests -v
```

The offline tests cover deterministic checks, speech alignment, WAV handling, cached requests, retries, budget gating, and a ten-row CLI run.

## AI assistance

I used ChatGPT and a coding agent to draft and review code, tests, and documentation, and to troubleshoot local runs. I supplied the listening labels used to calibrate silence detection.
