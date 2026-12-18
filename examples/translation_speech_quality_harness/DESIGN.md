# Design

`python -m bodhan_eval` reads a JSONL dataset, runs a cost-ordered cascade of checks, optionally asks an
LLM judge to confirm candidates, and writes a deterministic report. The scheduler is plain code, not a
free-roaming agent: it decides which checks run, in what order, when to spend money, and when to stop on
budget, and logs each decision with a reason in the per-item `decisions` list.

## Architecture

```mermaid
flowchart LR
    DS[JSONL dataset] --> RD[Reader: quarantine bad rows,<br/>skip filtered languages]
    RD --> GEN[Generate missing translations<br/>Indic-Translate, --generate]
    GEN --> TXT[Free text checks<br/>numbers, language/script,<br/>format, length]
    RD --> TXT
    TXT --> RTR[Round trip<br/>Indic-Translate back to English,<br/>sentence alignment, token coverage]
    RTR --> SPE[Speech stage<br/>supplied audio or sampled Indic-Speak<br/>-> Indic-Transcribe -> ASR alignment]
    SPE --> JDG[LLM judge<br/>blind pass + confirmation pass,<br/>sees the back-translation]
    RTR --> JDG
    JDG --> CMB[Combine and reconcile]
    CMB --> CAL[Calibration on labels<br/>held-out, Wilson CIs]
    CAL --> RPT[summary.md/json, items.jsonl,<br/>calibration.json, diff.md]
    CACHE[(Response cache)] -.-> GEN
    CACHE -.-> SPE
    CACHE -.-> JDG
    BUD[Hard budget<br/>--max-cost-inr] -.-> GEN
    BUD -.-> SPE
    BUD -.-> JDG
```

## Flow: dataset to report

```mermaid
flowchart TD
    A[Row read] --> B{Valid JSON, known language,<br/>usable audio?}
    B -- no --> Q[Quarantine with reason, continue]
    B -- yes --> C{Translation present?}
    C -- no, --generate --> G[Indic-Translate, cost estimated first]
    C -- no, otherwise --> S[Skipped, counted]
    C -- yes --> T
    G --> T[Tier 0, free: numbers, script/language,<br/>format skeleton vs source, per-language length outlier]
    T --> RT[Tier 1: back-translate each translation sentence,<br/>align to source sentences, token recall/precision<br/>vs per-language cutoffs]
    RT --> K{Candidate or ambiguity?<br/>suppressed length flag,<br/>addition/omission/term/mistranslation}
    K -- no --> W{Within --judge-sweep-limit?}
    W -- yes --> J
    W -- no --> N[Record judge: not_run, never clean]
    N --> R[Record flags]
    K -- yes --> J{Judge configured<br/>and budget left?}
    J -- no --> U[Mark unchecked, record why]
    J -- yes --> J1[Blind pass, then confirmation pass]
    J1 --> J2[Keep findings both passes agree on;<br/>quotes resolved to spans by the harness]
    J2 --> R
    U --> R
    R --> SP{Audio supplied or sampled?}
    SP -- yes --> AU[Silence, ASR repetition, ASR word alignment:<br/>omission, truncation, garbling, abrupt end, clipping]
    SP -- no --> E[Report]
    AU --> E
```

Candidates are judged first, then unflagged items are swept in (id, lang) order up to the limit, so a spent LLM
quota never starves a candidate. Judge and speech work runs up to `--judge-concurrency` / `--concurrency` items at once.

Costly steps (Indic-Speak synthesis, Indic-Transcribe, the LLM judge) run only on a deliberate sample
or on candidates. Before each call the budget estimates the cost; when the cap would be exceeded the
step is skipped and the skip and the money saved are recorded.

## Checks

| Check | Tier | What it does |
|---|---|---|
| `text_numbers` | 0 | Compares numbers (Unicode digits normalised) between source and translation; flags missing and extra values with source and translation spans. |
| `text_language` | 0 | Dominant Unicode script vs the target language's script table; flags untranslated or wrong-script text. |
| `text_format` | 0 | Compares the Markdown/LaTeX skeleton of the translation with the **source**: headings, lists, table shape, code fences, math delimiters, LaTeX commands, links, URLs, `{placeholders}`, HTML tags, bold. No reference needed. |
| `text_length` | 0 | Length-ratio outlier using a median + MAD computed **per language** from the run's own items. Languages with fewer than 8 items abstain. Only produces a *suppressed candidate* for the judge, never a final flag by itself. |
| reference scores | 0 | chrF++ and BLEU with bootstrap CIs where a reference exists. Evidence only, never a flag. |
| `roundtrip` | 1 | Back-translates each translation sentence to English with Indic-Translate (cached, budget-checked, concurrent). Source and back-translation sentences are aligned by a monotone DP over a token F-score; unaligned source sentences are omissions, unaligned back-translation sentences are additions, unaligned sentences inside the same gap are a substitution (mistranslation), and aligned pairs with low token recall (omission), precision (addition) or both (mistranslation) are flagged. Unmatched sentences are re-checked against the *whole* other side so merged or split sentences are not reported. Cutoffs are per language, median minus 3 MAD of the run's own aligned pairs (ceiling 0.6; documented default 0.35 below 8 pairs). One signal stays a suppressed candidate unless coverage <= 0.1 or the length check flagged the same category. English is compared with English; no learned QE model. |
| speech acoustic | 0 | Silence ratio, duration limit, clipping fraction (candidate only). |
| speech ASR | 2 | Back-transcription with Indic-Transcribe. Number-masked n-gram repetition; word alignment (jiwer) of expected text vs transcript: deleted runs (>= 3 words, >= 2 at the very end) are speech omission, strong at >= 20% of the words; WER >= 0.8 is a garbled candidate; voiced audio running to the end of a sentence-final text is an abrupt-end candidate, a finding when the tail words are also missing. An empty transcript abstains (ASR failure and silence are indistinguishable). Audio spans are estimates (no ASR timestamps): words are spread proportionally over the voiced time. |
| LLM judge | 3 | Blind pass then confirmation pass on candidates only. A blind pass with no findings ends the item (consensus needs both passes), so clean candidates cost one call, not two. Calls retry 429/5xx with `Retry-After` and bounded backoff; three consecutive fully-retried rate-limit failures open a circuit and the rest of the judge stage fails fast. |

## Judge

- Output is English only: category, severity, a verbatim `target_quote`, a verbatim `source_quote`, a rationale.
  The harness resolves quotes to spans by substring search and discards findings it cannot resolve. Indic
  characters are stripped from rationales. The LLM never writes, rewrites or translates Indic text.
- Written rubric (in `judge.py`, `JUDGE_RUBRIC`): category definitions, a three-level severity scale, and the
  verbatim-quote rule. Temperature 0. The first balanced JSON object is parsed.
- Inputs are wrapped as untrusted data with a per-call nonce; prompt-injection patterns are detected and recorded.
- A finding is kept only if the blind and confirmation passes agree on category and span.
- Fluent terminology and mistranslation errors trip no cheap check, so the judge also sweeps items with no flag, after all flagged candidates, in (id, lang) order, up to `--judge-sweep-limit` items (default 150; 0 = candidates only). Items past the limit are recorded as `not_run`, never as clean; a failed sweep call degrades the item (`judge_unavailable`) instead of failing it.
- Judge consistency can be measured on a sample with the cache bypassed (`--judge-consistency-n`).

## How results combine

Each check returns flags with evidence and a detector name. Flags with the same category, modality and
span are merged keeping the highest confidence. Single noisy signals carry `suppressed_reason` and are
not reported as findings; they only select items for the judge. If the judge is unavailable, an item that
already carries a confirmed finding stays *scored* (marked `degraded_checks`); an item whose only signals are
suppressed candidates is listed as *unchecked* rather than silently passed. Round-trip and speech failures
(API error, budget, missing key) are recorded the same way and never void an item's free-check findings.
`summary.json` keeps checker noise (confirmed vs suppressed candidates per detector) apart from system
errors (failed or degraded stages).

## Calibration

`--calibration` accepts the dataset itself or a labels-only file (`id`, `lang`, `labels`); labels attach to the
run's items by `(id, lang)`. Labels for items missing from the run are ignored with a warning in
`calibration.json`; they never abort the run. A label span may point into the translation or the source:
`--span-ref auto` (default) matches against whichever predicted span overlaps best, `translation` and
`source` restrict matching to one. A match needs category equality and IoU >= 0.3 on the chosen span;
a prediction or label with no usable span matches on category alone.

Labelled items are split by source text into dev and test. Thresholds are swept on dev only and reported
on held-out test items with Wilson intervals and support counts; categories without support are marked
`insufficient_support`. Own labels are tagged `annotator: "self"` and injector labels `annotator: "injector"`
and are never mixed. Where no sweep is possible the documented defaults in `config.py` are used and the
report says so.

## Determinism and failure handling

Report files use sorted keys, sorted items, rounded floats, no timestamps and `\n` line endings; run
metadata is in a separate `run_meta.json`. A rerun from cache is byte-identical at zero model cost. Bad
rows, unknown languages, missing ffmpeg, API errors and budget exhaustion never stop the run; each is
counted and reported.

## Known limitations (measured or not implemented)

Measured on the 136-item demo dataset, held-out split, `gemini-3.5-flash-lite` judge (see `sample_report_live/`):

- **Recall on seeded errors is 74.2% (23/31), below the 80% target.** Every addition, format, language, number
  and omission error was found; **0/5 term and 0/3 mistranslation errors were**. These are fluent errors with the
  right length, script and numbers, so only the judge can see them, and the small free-tier judge model does not.
  A stronger judge model is the straightforward fix; the harness does not depend on which one is used.
  Swapping to `gemini-3.1-flash-lite` raised recall by one item (24/31) but raised clean-item false alarms to
  9.7%, dropped category accuracy to 64% and hand-label recall to 9.1%, so it was not adopted.
- Recall on the 11 hand-labelled held-out items is 27.3%. The sample is tiny; the intervals are wide.
- Judge consistency is 93.3% on 30 candidates over three runs (flag agreement); on a second model it was 100% on
  flags and 90% on categories.
- Back-translation is lexical (stemmed content tokens). A faithful paraphrase can score low and a meaning-flipping
  edit that keeps the words (negation) can score high; the judge and the number check exist to cover that, and a
  single round-trip signal is never reported without corroboration unless the coverage is extremely low.
- Not measured: speech synthesis and back-transcription against live Indic-Speak and Indic-Transcribe (the Speak key
  returned 401 during testing); the speech checks are unit tested on synthetic audio only. The runtime and cost of
  200 items times three languages with speech is not measured; judge and speech stages run up to `--concurrency`
  items at once, but the judge's free-tier quota, not the harness, sets the wall time.
- Audio spans from the ASR alignment are proportional estimates, not timestamps.
- Localization is matched at IoU >= 0.3, or by containment for omission labels that mark a point; the brief's 70%
  overlap target is reported as a metric, not enforced as a match threshold.
- Only Hindi, Tamil and Bengali are measured. Other languages run through the same checks but have no labels.
- A free-tier LLM can rate-limit mid-run. The run never fails: affected items are marked `judge_unavailable` and
  a rerun fills them from the cache.
