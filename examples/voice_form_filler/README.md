# Form Saathi: a voice form filler

> Photograph a blank paper form, answer its questions aloud in your own language, and get the form back filled in, with every answer in the right box and in the script the form expects.

**Bodhan models:** `indic-ocr`, `indic-translate`, `indic-transliterate`, `indic-speak`, `indic-transcribe`
**Languages shown:** Tamil, Hindi and Bengali speakers; English and Hindi forms (all 22 languages are selectable)
**Format:** Streamlit app + CLI, Python 3.10+

![A Tamil speaker's answers on an English bank form photographed with a phone, and a Bengali speaker's answers on a Hindi scholarship form](docs/images/filled_forms.png)

## What it does

Paper forms for bank accounts, scholarships and clinic registration are printed in English or in one state language. The people filling them often speak another language, so they depend on a helper, and they sign a form they cannot read. Names cause trouble too: "சுனிதா" ends up as Sunita, Sunitha or Suneeta on different documents.

Form Saathi works through a form the way a patient helper would:

1. **Reads the blank form** with `indic-ocr` and finds every field, the blank line, letter boxes or tick boxes it belongs to, and what kind of answer it wants (name, date, phone, PIN, choice…).
2. **Asks each question aloud** in the user's language (`indic-translate` + `indic-speak`), and explains jargon such as *nominee* or *PIN code*.
3. **Listens to the answer** (`indic-transcribe`) and turns it into what the form needs: spoken dates become `15/08/1990`, "six lakh two thousand and one" becomes `602001`, and "பெண்" ticks *Female*.
4. **Writes it in the right script:** names are transliterated (`indic-transliterate`, சுனிதா தேவி → SUNITHA DEVI), descriptions are translated (விவசாயி → Farmer).
5. **Reads the answer back** and asks "is that right?". When the form is complete it reads the whole thing back before you print and sign it.

Sensitive fields (Aadhaar, PAN, account numbers) are never asked about. They are left blank for the person to write by hand.

## Setup

```bash
cd examples/voice_form_filler
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then paste your key from https://console.bodhan.ai
python tools/make_sample_forms.py   # optional: draws the sample forms into sample_data/ (the app also does this on first use)
```

The key needs access to all five models. You can also use one key per model (`BODHAN_OCR_API_KEY`, …; see `.env.example`).

**Fonts for Indic output.** Answers on a Hindi (or Tamil, Bengali…) form are drawn with a font for that script. macOS and Windows already have suitable fonts. On Linux run `sudo apt install fonts-noto-core`, or drop Noto Sans fonts into `assets/fonts/`. Pillow also needs `libraqm` to join Indic letters correctly. Check with `python -c "from PIL import features; print(features.check('raqm'))"`. If it prints `False`, run `brew install libraqm` or `sudo apt install libraqm0`. The app shows a warning when shaping is unavailable. English forms are not affected.

## Run

**The app**

```bash
streamlit run app.py          # opens http://localhost:8501
```

Pick your language and a voice in the sidebar, then upload a photo or PDF of a form (or choose a sample) and press **Read the form**. Check the detected fields; untick anything you would rather fill by hand. Then answer each question with the microphone, confirm by voice or with the buttons, and download the filled PNG or PDF. **Read the whole form to me** plays everything back in your language.

The app runs on this computer only (`127.0.0.1`, see `.streamlit/config.toml`) and has no login. Don't bind it to `0.0.0.0` or put it on a network as it is.

**Without the UI**

```bash
python -m form_saathi detect sample_data/clinic_registration_en.photo.jpg   # fields + outputs/*_fields.png
python -m form_saathi demo bank_account_form_en --lang ta --photo           # a simulated interview
python -m form_saathi fill sample_data/bank_account_form_en.png answers.json
```

`demo` stands in for the person: each sample answer is spoken by `indic-speak` in the chosen language, then goes through exactly the app's path (`indic-transcribe` → normalise → script policy → confirmation). It writes the filled form, a PDF and the spoken read-back to `outputs/`.

**Measure it**

```bash
python tools/evaluate.py                  # field detection on every sample form and its phone-photo version
python tools/evaluate.py --loopback hi    # voice: speak each answer in Hindi, transcribe, normalise, compare
pip install -r requirements-dev.txt && pytest tests   # offline unit tests, no key needed
```

## How it works

![Form Saathi architecture: understand the form (OpenCV geometry + indic-ocr text), a voice interview per field (translate, speak, transcribe, normalise, transliterate or translate, confirm), then fill and read back](docs/images/architecture.png)

<sub>Source: [docs/architecture.html](docs/architecture.html) (re-render command at the top of the file).</sub>

1. **Ingest** (`ingest.py`). The page is scaled to A4 at 150 DPI and straightened. For phone photos, shadows are divided out.
2. **Geometry from OpenCV** (`regions.py`). This finds answer lines (solid and dotted), tick boxes, letter-by-letter (comb) boxes, empty table cells, signature boxes and rows of printed text. A box only counts if it has a straight rule on all four sides, because the Devanagari headline (shirorekha) and the letter stems also close rectangle-like holes. A line only counts as an answer line if nothing hangs below it, because a headline is a long horizontal stroke too.
3. **Text from `indic-ocr`** (`field_detect.py`). OCR runs on a copy of the page with every line and box erased. `indic-ocr` returns the label text accurately but in one block per region (all of a form's labels share a single box), so the OCR lines are matched to OpenCV text rows by dynamic programming over estimated character counts and block positions. Words are then split across the segments of a row by width, which separates "Nominee Name: … Relationship: …". Labels on non-English forms are glossed in English with `indic-translate`, so one set of rules recognises *name / date / mobile / PIN / gender…* in every language.
4. **The interview** (`dialogue.py`). Questions are generated in English from the field's kind and label, then translated, so all 22 languages work without hand-written prompts.
5. **Understanding the answer** (`normalize.py`, `indic_numbers.py`). Digits in any Indic script are read directly. Spoken numbers and dates are parsed in English after translation, except for Hindi-belt languages and Bengali. There the roman transliteration is parsed with a number-word table instead, because translation gets number words wrong (see below). Anything that fails validation (a 9-digit phone, a 5-digit PIN, a garbled transcript) triggers the question again.
6. **Writing it** (`script_policy.py`, `render.py`). Every answer goes into its own region, in a font for its script, sized to match the printed labels. Comb boxes get one character each, choices get a tick, and long addresses wrap onto the next line.

### Translate or transliterate?

| Field kind | Form in the user's language | English form | Form in another Indic language |
|---|---|---|---|
| Names, villages, towns | as spoken | transliterate → roman | transliterate → roman → form's script |
| Address (3+ words) | as spoken | translate (keeps place names, தெரு → *Street*) | translate |
| Occupation, relationship, complaint | as spoken | translate | translate |
| Date, phone, PIN, number | digits | digits | digits |
| Choice | tick the matching option | tick | tick |

One- and two-word addresses are treated as place names. Translating them invents meanings: a misheard "Kottur" came back as "Knock".

## Results

All numbers come from the synthetic sample forms. `tools/make_sample_forms.py` draws each form and records the ground truth while drawing; the repository keeps `sample_data/` out of git, so they are generated rather than committed. Numbers were measured with macOS system fonts; other fonts give slightly different pages. Each form also has a phone-photo version with a 1–2° tilt, blur, uneven warm light, noise and JPEG compression.

| Form | Fields | Found | Kind right | Answer lands in the right place |
|---|---|---|---|---|
| Bank account form, English | 13 | 100% | 100% | 100% |
| ↳ phone photo | 13 | 100% | 100% | 100% |
| Scholarship form, Hindi (dotted lines, comb boxes) | 11 | 100% | 100% | 100% |
| ↳ phone photo | 11 | 100% | 100% | 100% |
| Clinic registration, English (table layout) | 9 | 100% | 100% | 100% |
| ↳ phone photo | 9 | 100% | 100% | 100% |

Voice loopback (`--loopback`): each answer was spoken with `indic-speak`, transcribed and normalised. Tamil got 19 of 19 right, Hindi 17 of 17 and Bengali 10 of 10. That covers names, dates in words, phone numbers, PIN codes said as whole numbers ("seven lakh forty-two thousand…"), ages, incomes and choices.

These are synthetic forms with clean printing, so real forms were tested as well.

### Real forms

Page 1 of 18 public blank forms was run through detection: UIDAI Aadhaar (English and Hindi), ECI Form 6 (English and Bengali), PAN 49A, PMJDY, SBI, PNB, Bank of Baroda, Union Bank, Canara, India Post and SBI Form 121. Real forms have no answer key, so the 14 field maps reviewed so far were graded by eye (the PNB, Canara Telugu, Bank of Baroda CKYC and RTGS-slip runs are not graded yet).

| Outcome | Forms | What works / what doesn't |
|---|---|---|
| Most fields usable | PMJDY account opening, PAN 49A, SBI Form 121, Union Bank KYC (Hindi/English) | Label cell → answer cell tables and rows of letter boxes, including boxes printed under their label |
| About half | Aadhaar Form 1 (English), ECI Form 6 (English, Bengali), Canara request form | Misses tick boxes that come before their text and some labels inside long sentences |
| Few fields | Aadhaar Form 1 (Hindi), Canara pay-in slip | Dense multi-column rows get merged; stacked Hindi-over-English labels split into fragments |
| `indic-ocr` failed (502 at every size) | SBI, Bank of Baroda, Union Bank (Tamil) and India Post account-opening forms | Nothing to align; see the OCR notes |

So on real paperwork Form Saathi is a strong first draft rather than a finished form. The **Check the fields** step is where the helper unticks noise and fixes labels before the interview.

![Detected fields on the phone photo of the table-style clinic form: blue labels, green answer areas, orange tick boxes](docs/images/fields_clinic_photo.png)

## What we learned about the APIs

These shaped the design and might help other recipe authors. [docs/OCR_EVALUATION.md](docs/OCR_EVALUATION.md) has the details, including a proposal for improving `indic-ocr` on forms.

- **`indic-ocr` and form layouts.** On a form with lines and boxes, OCR often fails with `502 … recognizer did not return a usable transcription (truncated)`, even with `max_tokens=8192`. Erasing the structure first fixes most cases; `field_detect.ocr_page` then falls back to the original page and to smaller sizes. Whether a page fails can depend on tiny pixel differences.
- **One block per region.** All the labels of a form come back in a single `List` block with one bounding box, so field positions have to come from elsewhere (here, OpenCV).
- **Never erase the shirorekha.** If the Devanagari headline is removed, `indic-ocr` reads Hindi as Gujarati.
- **Number words don't translate reliably.** `indic-translate` turned पचासी हज़ार (85,000) into "fifty thousand", পঁচাশি হাজার into "forty five thousand" and दो मार्च into "on march". `indic-transliterate` keeps them faithfully (*Pachasi hajar*), so numbers are parsed from the roman form.
- **Routes.** `POST /translate` and `POST /transliterate` currently return 404 (issue #34). Both models answer on `/v1/chat/completions`, and the client switches automatically. On that route `indic-transliterate` ignores `language` and `script`, so the target script goes into the message.
- **Rate limits.** Besides the per-key limit (120 requests per window, shown in `x-ratelimit-api_key-*` headers), bursts can hit a model-level `429 Maximum rate limit reached for the model` with no `Retry-After`. The client waits 8 s and then 20 s before giving up. It does not loop.
- **Occasional garbled transcripts.** `indic-transcribe` once returned a single character repeated hundreds of times for a clip it had transcribed correctly earlier. Form Saathi rejects such output and asks again.

## Privacy

- Form images and voice recordings are sent to `api.bodhan.ai` to be processed. Nothing is sent anywhere else, and no other AI service is used.
- `outputs/cache/` stores OCR results of blank forms and the audio and translations of **questions** only, so repeat runs are fast. Everything derived from a person's answers goes through a client that keeps nothing on disk (`BodhanClient.ephemeral()`).
- Sensitive ID fields are skipped by design. The sample forms and names are made up.

## Limitations

- One page at a time (the first page of a PDF). Signatures, photos and stamps are left for the person.
- Field detection assumes printed forms with visible answer areas (lines, dots, boxes, table cells). Handwritten or free-layout forms, and very skewed or folded photos, need the field review step.
- Field kinds come from English keywords on the label's English gloss. Unusual labels fall back to *text*, which the helper can change in the review table.
- Each recording is capped at about 25 s (`indic-transcribe` takes about 30 s per request).
- Cost per form of about 12 fields is roughly 1–4 OCR pages (more if fallbacks run), 12–25 short recordings, about 30 speech clips and about 50 short translations. Questions are cached, so a second form of the same kind costs much less.

## Files

```
app.py                    Streamlit UI (localhost only)
form_saathi/
  bodhan_client.py        all five Bodhan calls: caching, route fallback, 429 back-off, readable errors
  ingest.py               load photo/PDF, scale, straighten, flatten lighting
  regions.py              OpenCV geometry: lines, dots, tick boxes, comb cells, table cells, text rows
  field_detect.py         OCR ladder, OCR↔CV alignment, labels → fields with answer regions
  normalize.py            spoken answer → value (digits, dates, phone, PIN, choices, yes/no)
  indic_numbers.py        Hindi/Bengali number words from transliteration
  script_policy.py        translate vs transliterate
  dialogue.py             the interview state machine, questions, read-back
  render.py               writing answers onto the page, PNG/PDF export
  __main__.py             CLI: detect / fill / demo
form_saathi/samples.py       synthetic forms + ground truth + phone-photo variants (tools/make_sample_forms.py runs it)
tools/evaluate.py            detection metrics and the voice loopback
tests/                       offline unit tests (HTTP mocked)
```
