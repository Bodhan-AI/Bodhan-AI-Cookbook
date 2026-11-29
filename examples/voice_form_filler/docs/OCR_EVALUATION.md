# indic-ocr on forms: what we observed, and how it could be trained to do better

Form Saathi needs two things from OCR: the **text** of every label, and **where** each label and its answer space sit on the page. `indic-ocr` is excellent at the first and not designed for the second. This note records what we measured while building the recipe (27–28 Nov 2026), then proposes a way to train the missing capability. It also suggests a benchmark for it, since there is no public form-understanding dataset for Indian languages.

## Observations

| # | What happened | How to reproduce | How Form Saathi copes |
|---|---|---|---|
| F1 | A 150 DPI form with answer lines, comb boxes and tick boxes returns `502 recognizer did not return a usable transcription … (truncated)`. Raising `max_tokens` to 8192 does not help. | `sample_data/bank_account_form_en.png` sent as is | Erase lines and boxes before OCR (`regions.clean_page`), then fall back through original → 1200 px → 877 px |
| F2 | Whether a page fails depends on small pixel differences: the same form resized to 877 px passed every time with one resize filter (BICUBIC) and failed every time with another (LANCZOS), and erasing tick boxes by filling them instead of tracing their outline flipped a pass into a fail. | Resize the bank form to 877 px with BICUBIC vs LANCZOS | The fallback ladder above. Every attempt is logged in `FormSchema.ocr_notes` |
| F3 | All field labels of a form come back as **one `List` block** with one bounding box. There are no line-level or field-level boxes. | Any of the sample forms | Positions come from OpenCV. OCR lines are aligned to OpenCV text rows by dynamic programming |
| F4 | Comb boxes are miscounted: date-of-birth 8 cells → `[ ]`×5, PIN 6 cells → `[ ]`×4. Stray box edges come back as LaTeX: `$\quad \lfloor \text{Male}$`. | Bank form at 877 px (the size that passes) | Box structure comes from OpenCV. LaTeX and HTML are stripped from the text |
| F5 | Removing the Devanagari headline (shirorekha) makes the model read Hindi as **Gujarati script**: राज्य छात्रवृत्ति → રાજ્ય છાત્રવૃત્તિ. | Erase long horizontal strokes from a Hindi title | Only erase lines with nothing hanging below them |
| F6 | A two-column table form comes back as HTML `<table>` for some regions and as a `List` for others, and some label cells were dropped when the page was split into strips. | `sample_data/clinic_registration_en.png` | Table cells are turned into lines before alignment. The page is never split into strips |
| F8 | On real forms, 4 of 18 first pages could not be read at all: the dense account-opening forms of SBI, Bank of Baroda, Union Bank (Tamil) and India Post. Each returned 502 on the cleaned page, the original page, and at 1200 px and 877 px. | `real forms` run, Nov 2026 | Strip-wise OCR as a last resort: the page is cut at blank gaps between rows (`ocr_in_strips`) |
| F9 | Plausible-word substitutions in English labels on PAN Form 49A: "Room" → "River", "Premises" → "Exercises", "Pincode / Zip code" → "Province, Zone, race", "Country" → "Currency". These look like real words, so they are hard to catch automatically. | PAN 49A, cleaned page | The helper reviews and renames fields before the interview |
| F7 | `conf` scores the layout class, not the reading, so it can't flag a misread label. | n/a | The helper reviews the fields |

Text accuracy itself was excellent on every label in English and Hindi, including reading order. The issues are all about **layout**: blocks are too coarse for forms, and the recognizer degenerates on box-heavy regions.

## What a form-aware indic-ocr would return

```json
{"blocks": [...],
 "fields": [{"label": "Date of Birth (DD/MM/YYYY)", "label_bbox": [80, 366, 452, 392],
             "answer": {"type": "comb", "cells": [[470, 361, 508, 399], ...]},
             "kind_hint": "date"}]}
```

That is: line-level boxes for text, plus a key–value pairing of each **label** with its **answer area** (`line`, `dotted`, `comb`, `checkbox`, `table_cell`, `box`). It is the same task FUNSD and XFUND define for forms ("question / answer" linking). Neither dataset covers an Indian language: FUNSD is English only, and XFUND covers zh, ja, es, fr, it, de and pt.

## Proposed training method

**1. Data: synthetic first, real for testing.**
- Extend `tools/make_sample_forms.py` into a generator. Field templates (name, date, address, PIN, Aadhaar, gender…) with translations in all 22 languages. Randomised layouts: single column, two columns, tables, mixed. Answer-area styles (solid, dotted, comb, boxes, cells), fonts (Noto families plus common government typefaces), and sizes. Every item comes with free, exact labels: text, line boxes, field boxes, answer regions and pairings.
- Degrade the renders to look like phone photos and scans: perspective and folds, blur, shadows, colour casts, JPEG, faint printing, *and partially filled forms* (handwriting in some fields, which the model must not mistake for labels).
- Real evaluation set: about 300 public blank government and bank forms (many are downloadable PDFs), photographed on phones and labelled by hand with the same schema. Keep it **for testing only**, split by issuing department so the test layouts are unseen.

**2. Model changes.**
- Layout head: add classes `form-label`, `answer-line`, `answer-comb`, `answer-checkbox`, `answer-cell`, `answer-box`, and predict at **line granularity** inside `List` and `Table` regions.
- Pairing head: a light relation module (e.g. biaffine scoring over block embeddings and relative geometry) that links each label to its answer areas. Train it on the generator's pairings.
- Recognizer robustness: hard-example training on crops that contain rules and boxes, so the decoder learns to emit `[ ]` / nothing instead of looping (F1, F4). An explicit stop on repeated tokens would also turn today's 502s into partial output.
- Script robustness: augment with broken or erased headlines and with mixed scripts, and add a script-consistency loss per block (F5).

**3. Curriculum and mining.**
- Train on clean synthetic forms, then degraded ones, then a small real-form fine-tuning split.
- Mine production failures, including every 502 and every low-confidence block. Re-render them synthetically with the same layout and new text to multiply the hard cases.

**4. Metrics (all on the real test set).**
- Field detection: precision and recall of label boxes (IoU ≥ 0.5).
- Pairing F1: a label is linked to the right answer area.
- Placement accuracy: the centre of the predicted answer area falls inside the true one. This is the number that matters for writing on the form.
- CER per script, and the **502 rate** per 1,000 form pages.
- Per-language breakdown for at least hi, bn, ta, te, mr, gu, kn, ml, or, pa and ur.

Form Saathi's `tools/evaluate.py` already computes the detection and placement metrics against generator ground truth. It is a ready harness for testing any new `indic-ocr` version.
