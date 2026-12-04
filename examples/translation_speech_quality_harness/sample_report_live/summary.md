# Bodhan Quality Evaluation

- Items: 136
- Flags: 97
- Quarantined: 0
- Skipped: 0
- Coverage: 1.000000 (136/136)
- Failed checks: 0
- Scored with a degraded stage (e.g. judge off): 0
- Cost: INR 0.0
- Judge: 136 complete, 0 unavailable, 0 disabled
- Judge sweep of unflagged items: 98 judged, 0 not run (over the sweep limit)

## Targets

Held-out test split only. `injector` labels are programmatic errors; `self` labels are hand annotations. Status `not measured` means no support, not a pass.

| Annotator | Target | Required | Measured | Support | Status |
|---|---|---|---:|---:|---|
| injector | Recall on seeded errors | >= 80% | 74.2% | 31 | missed |
| injector | Clean items flagged | <= 10% | 3.2% | 31 | met |
| injector | Localization (mean span overlap) | >= 70% | 100.0% | 23 | met |
| injector | Category correct | >= 70% | 78.3% | 23 | met |
| self | Recall on seeded errors | >= 80% | 27.3% | 11 | missed |
| self | Clean items flagged | <= 10% | 3.2% | 31 | met |
| self | Localization (mean span overlap) | >= 70% | 76.7% | 3 | met |
| self | Category correct | >= 70% | 100.0% | 3 | met |
| - | Judge consistency | >= 90% | 93.3% | 30 | met |

## Coverage by language

- bn: 33/33 (1.000000)
- hi: 65/65 (1.000000)
- ta: 38/38 (1.000000)

## Checker noise (per detector)

| Detector | Confirmed | Suppressed candidates |
|---|---:|---:|
| llm\_judge | 22 | 0 |
| roundtrip | 22 | 8 |
| text\_format | 9 | 0 |
| text\_language | 7 | 0 |
| text\_length | 0 | 19 |
| text\_numbers | 10 | 0 |

## Held-out label metrics

- Evaluation status: ok
- Source groups: dev=33, test=33
- Test items: 73

### Annotator: injector

| Language | Category | Gold support | Predicted | Precision (95% Wilson CI) | Recall (95% Wilson CI) | Span overlap | Category accuracy |
|---|---|---:|---:|---|---|---:|---:|
| bn | addition | 1 | 1 | 1.000000 (0.206543, 1.000000) | 1.000000 (0.206543, 1.000000) | 1.000000 | — |
| bn | language | 2 | 2 | 1.000000 (0.342372, 1.000000) | 1.000000 (0.342372, 1.000000) | 1.000000 | — |
| bn | mistranslation | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| bn | number | 0 | 2 | 0.000000 (0.000000, 0.657628) | 0.000000 (0.000000, 0.000000) | 0.000000 | — |
| bn | term | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| bn | all categories (span-matched) | 3 | 3 | — | — | — | 1.000000 (0.438494, 1.000000) |
| bn | clean false alarms | — | 1 / 5 | 0.200000 (0.036223, 0.624472) | — | — | — |
| hi | addition | 2 | 4 | 0.500000 (0.150036, 0.849964) | 1.000000 (0.342372, 1.000000) | 1.000000 | — |
| hi | format | 3 | 3 | 1.000000 (0.438494, 1.000000) | 1.000000 (0.438494, 1.000000) | 1.000000 | — |
| hi | language | 3 | 3 | 1.000000 (0.438494, 1.000000) | 1.000000 (0.438494, 1.000000) | 1.000000 | — |
| hi | mistranslation | 2 | 1 | 0.000000 (0.000000, 0.793457) | 0.000000 (0.000000, 0.657628) | 0.000000 | — |
| hi | number | 2 | 2 | 1.000000 (0.342372, 1.000000) | 1.000000 (0.342372, 1.000000) | 1.000000 | — |
| hi | omission | 2 | 2 | 1.000000 (0.342372, 1.000000) | 1.000000 (0.342372, 1.000000) | 1.000000 | — |
| hi | term | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| hi | all categories (span-matched) | 12 | 12 | — | — | — | 0.750000 (0.467690, 0.911060) |
| hi | clean false alarms | — | 0 / 15 | 0.000000 (0.000000, 0.203889) | — | — | — |
| ta | addition | 2 | 3 | 0.666667 (0.207655, 0.938510) | 1.000000 (0.342372, 1.000000) | 1.000000 | — |
| ta | format | 3 | 3 | 1.000000 (0.438494, 1.000000) | 1.000000 (0.438494, 1.000000) | 1.000000 | — |
| ta | language | 1 | 1 | 1.000000 (0.206543, 1.000000) | 1.000000 (0.206543, 1.000000) | 1.000000 | — |
| ta | mistranslation | 0 | 2 | 0.000000 (0.000000, 0.657628) | 0.000000 (0.000000, 0.000000) | 0.000000 | — |
| ta | number | 1 | 1 | 1.000000 (0.206543, 1.000000) | 1.000000 (0.206543, 1.000000) | 1.000000 | — |
| ta | omission | 1 | 1 | 1.000000 (0.206543, 1.000000) | 1.000000 (0.206543, 1.000000) | 1.000000 | — |
| ta | term | 3 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.561506) | 0.000000 | — |
| ta | all categories (span-matched) | 8 | 8 | — | — | — | 0.750000 (0.409270, 0.928522) |
| ta | clean false alarms | — | 0 / 11 | 0.000000 (0.000000, 0.258840) | — | — | — |

### Annotator: self

| Language | Category | Gold support | Predicted | Precision (95% Wilson CI) | Recall (95% Wilson CI) | Span overlap | Category accuracy |
|---|---|---:|---:|---|---|---:|---:|
| bn | mistranslation | 3 | 1 | 1.000000 (0.206543, 1.000000) | 0.333333 (0.061490, 0.792345) | 1.000000 | — |
| bn | number | 0 | 1 | 0.000000 (0.000000, 0.793457) | 0.000000 (0.000000, 0.000000) | 0.000000 | — |
| bn | term | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| bn | all categories (span-matched) | 1 | 1 | — | — | — | 1.000000 (0.206543, 1.000000) |
| bn | clean false alarms | — | 1 / 5 | 0.200000 (0.036223, 0.624472) | — | — | — |
| hi | mistranslation | 1 | 1 | 1.000000 (0.206543, 1.000000) | 1.000000 (0.206543, 1.000000) | 0.300000 | — |
| hi | omission | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| hi | term | 4 | 1 | 1.000000 (0.206543, 1.000000) | 0.250000 (0.045586, 0.699364) | 1.000000 | — |
| hi | all categories (span-matched) | 2 | 2 | — | — | — | 1.000000 (0.342372, 1.000000) |
| hi | clean false alarms | — | 0 / 15 | 0.000000 (0.000000, 0.203889) | — | — | — |
| ta | mistranslation | 1 | 0 | 0.000000 (0.000000, 0.000000) | 0.000000 (0.000000, 0.793457) | 0.000000 | — |
| ta | all categories (span-matched) | 0 | 0 | — | — | — | 0.000000 (0.000000, 0.000000) |
| ta | clean false alarms | — | 0 / 11 | 0.000000 (0.000000, 0.258840) | — | — | — |
