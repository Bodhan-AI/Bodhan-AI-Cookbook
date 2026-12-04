# Bodhan Quality Evaluation

- Items: 136
- Flags: 45
- Quarantined: 0
- Skipped: 17
- Coverage: 0.875000 (119/136)
- Failed checks: 17
- Scored with a degraded stage (e.g. judge off): 136
- Cost: INR 0.0
- Judge: 0 complete, 0 unavailable, 19 disabled

## Targets

Held-out test split only. `injector` labels are programmatic errors; `self` labels are hand annotations. Status `not measured` means no support, not a pass.

| Annotator | Target | Required | Measured | Support | Status |
|---|---|---|---:|---:|---|
| injector | Recall on seeded errors | >= 80% | 48.4% | 31 | missed |
| injector | Clean items flagged | <= 10% | 3.2% | 31 | met |
| injector | Localization (mean span overlap) | >= 70% | 100.0% | 15 | met |
| injector | Category correct | >= 70% | 100.0% | 15 | met |
| self | Recall on seeded errors | >= 80% | 0.0% | 11 | missed |
| self | Clean items flagged | <= 10% | 3.2% | 31 | met |
| self | Localization (mean span overlap) | >= 70% | — | 0 | not measured |
| self | Category correct | >= 70% | — | 0 | not measured |
| - | Judge consistency | >= 90% | — | 0 | not measured |

## Coverage by language

- bn: 32/33 (0.969697)
- hi: 54/65 (0.830769)
- ta: 33/38 (0.868421)

## Checker noise (per detector)

| Detector | Confirmed | Suppressed candidates |
|---|---:|---:|
| text\_format | 9 | 0 |
| text\_language | 7 | 0 |
| text\_length | 0 | 19 |
| text\_numbers | 10 | 0 |

## System errors and degraded stages

- judge\_disabled\_for\_candidates: 17
- judge\_unavailable: 2
- roundtrip\_disabled: 136

## Unchecked items

- clean-in22-gen-68-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- inj-addition-in22-gen-25-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- inj-addition-in22-gen-3-ta (ta): failed_checks — ['judge_disabled_for_candidates']
- inj-addition-in22-gen-36-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- inj-addition-in22-gen-65-bn (bn): failed_checks — ['judge_disabled_for_candidates']
- inj-addition-in22-gen-65-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- inj-addition-in22-gen-9-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- inj-addition-in22-gen-92-ta (ta): failed_checks — ['judge_disabled_for_candidates']
- inj-omission-in22-gen-10-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- inj-omission-in22-gen-31-ta (ta): failed_checks — ['judge_disabled_for_candidates']
- inj-omission-in22-gen-34-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- inj-omission-in22-gen-5-ta (ta): failed_checks — ['judge_disabled_for_candidates']
- inj-omission-in22-gen-84-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- inj-omission-in22-gen-86-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- self-in22-gen-45-hi (hi): failed_checks — ['judge_disabled_for_candidates']
- self-in22-gen-46-ta (ta): failed_checks — ['judge_disabled_for_candidates']
- self-in22-gen-73-hi (hi): failed_checks — ['judge_disabled_for_candidates']

## Held-out label metrics

- Evaluation status: ok
- Source groups: dev=33, test=33
- Test items: 73

### Annotator: injector

| Language | Category | Gold support | Predicted | Precision (95% Wilson CI) | Recall (95% Wilson CI) | Span overlap | Category accuracy |
|---|---|---:|---:|---|---|---:|---:|
| bn | addition | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| bn | language | 2 | 2 | 1.000000 (0.342372, 1.000000) | 1.000000 (0.342372, 1.000000) | 1.000000 | — |
| bn | mistranslation | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| bn | number | 0 | 2 | 0.000000 (0.000000, 0.657628) | 0.000000 (0.000000, 0.000000) | 0.000000 | — |
| bn | term | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| bn | all categories (span-matched) | 2 | 2 | — | — | — | 1.000000 (0.342372, 1.000000) |
| bn | clean false alarms | — | 1 / 5 | 0.200000 (0.036223, 0.624472) | — | — | — |
| hi | addition | 2 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.657628) | 0.000000 | — |
| hi | format | 3 | 3 | 1.000000 (0.438494, 1.000000) | 1.000000 (0.438494, 1.000000) | 1.000000 | — |
| hi | language | 3 | 3 | 1.000000 (0.438494, 1.000000) | 1.000000 (0.438494, 1.000000) | 1.000000 | — |
| hi | mistranslation | 2 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.657628) | 0.000000 | — |
| hi | number | 2 | 2 | 1.000000 (0.342372, 1.000000) | 1.000000 (0.342372, 1.000000) | 1.000000 | — |
| hi | omission | 2 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.657628) | 0.000000 | — |
| hi | term | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| hi | all categories (span-matched) | 8 | 8 | — | — | — | 1.000000 (0.675584, 1.000000) |
| hi | clean false alarms | — | 0 / 15 | 0.000000 (0.000000, 0.203889) | — | — | — |
| ta | addition | 2 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.657628) | 0.000000 | — |
| ta | format | 3 | 3 | 1.000000 (0.438494, 1.000000) | 1.000000 (0.438494, 1.000000) | 1.000000 | — |
| ta | language | 1 | 1 | 1.000000 (0.206543, 1.000000) | 1.000000 (0.206543, 1.000000) | 1.000000 | — |
| ta | number | 1 | 1 | 1.000000 (0.206543, 1.000000) | 1.000000 (0.206543, 1.000000) | 1.000000 | — |
| ta | omission | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| ta | term | 3 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.561506) | 0.000000 | — |
| ta | all categories (span-matched) | 5 | 5 | — | — | — | 1.000000 (0.565509, 1.000000) |
| ta | clean false alarms | — | 0 / 11 | 0.000000 (0.000000, 0.258840) | — | — | — |

### Annotator: self

| Language | Category | Gold support | Predicted | Precision (95% Wilson CI) | Recall (95% Wilson CI) | Span overlap | Category accuracy |
|---|---|---:|---:|---|---|---:|---:|
| bn | mistranslation | 3 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.561506) | 0.000000 | — |
| bn | number | 0 | 1 | 0.000000 (0.000000, 0.793457) | 0.000000 (0.000000, 0.000000) | 0.000000 | — |
| bn | term | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| bn | all categories (span-matched) | 0 | 0 | — | — | — | 0.000000 (0.000000, 0.000000) |
| bn | clean false alarms | — | 1 / 5 | 0.200000 (0.036223, 0.624472) | — | — | — |
| hi | mistranslation | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| hi | omission | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| hi | term | 4 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.489900) | 0.000000 | — |
| hi | all categories (span-matched) | 0 | 0 | — | — | — | 0.000000 (0.000000, 0.000000) |
| hi | clean false alarms | — | 0 / 15 | 0.000000 (0.000000, 0.203889) | — | — | — |
| ta | mistranslation | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| ta | all categories (span-matched) | 0 | 0 | — | — | — | 0.000000 (0.000000, 0.000000) |
| ta | clean false alarms | — | 0 / 11 | 0.000000 (0.000000, 0.258840) | — | — | — |
