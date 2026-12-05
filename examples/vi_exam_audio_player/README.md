# vi_exam_audio_player

> Turns a CBSE question-paper PDF (Hindi or English) into question-by-question audio with an offline player that visually impaired students can drive by keyboard or by voice.

**Bodhan models:** indic-ocr, indic-speak, indic-transliterate, indic-transcribe (evaluation only)
**Languages shown:** Hindi, English
**Format:** CLI pipeline plus an offline HTML player and exam bundle

## What it does

Visually impaired students usually depend on a human reader for exam papers, and screen readers stumble on Hindi PDFs (CBSE's Hindi text layer extracts as garbage) and on numbers, units and formulas. This recipe reads a CBSE sample paper:

- the text layer for English papers, `indic-ocr` for Hindi and scanned ones
- splits it into sections and questions with their marks
- rewrites numbers, units and formulas into words
- voices every question with `indic-speak`

The result is a self-contained player:

- **Navigation:** next, previous and repeat, jump to a question, hear the options and the marks
- **Exam tools:** a timer that includes CBSE's compensatory time, flags, a done/left list, captions and large text
- **VI mode:** swaps in CBSE's own alternatives for map and picture questions
- **Voice commands:** recognised **offline** in the browser

Papers are processed ahead of time; during an exam nothing calls an API.

## Setup

```bash
cd examples/vi_exam_audio_player
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then paste your keys from https://console.bodhan.ai (one per model, or one shared key)
```

## Run

```bash
python main.py fetch                                 # CBSE 2025-26 Class 10 sample papers -> sample_data/ (not committed)
python main.py build sample_data/Science-SQP_hi.pdf  # one paper: about 40 min and ₹15 (speech is rate-limited)
python main.py build sample_data/*.pdf               # all four papers (marking schemes are skipped)
python main.py build sample_data/Science-SQP.pdf --no-audio   # free: parse and a text-only player, no speech
```

Each paper lands in `outputs/<paper>/`:

| File | Contents |
| --- | --- |
| `report.md` | The checks: question count, marks total, anything that could not be read |
| `player.html` | The player. Open it in Chrome and press Space; **H** lists the keys. |
| `audio/` | One WAV per question, plus one per VI alternative |

For exam laptops, make one folder that needs no internet:

```bash
python voice.py fetch      # offline voice recogniser + small Hindi and Indian-English models (about 88 MB, once)
python main.py bundle      # -> outputs/exam_bundle/
```

Copy `outputs/exam_bundle/` to the laptop and run `start.command` (Mac, Linux) or `start.bat` (Windows). The script serves the folder on `http://127.0.0.1:8765` with Python's built-in server and opens the paper list. The laptop needs Chrome and Python, and no internet. Voice needs that local address: browsers block the microphone and model files on `file://`. Opened straight from disk, everything else still works.

### Keys and voice commands

| Key | Voice (English / Hindi) | Does |
| --- | --- | --- |
| Space | play, pause / चलाओ, रुको | Play or pause |
| N / P | next question / अगला प्रश्न; previous / पिछला | Next or previous question |
| R | repeat / दोबारा | Repeat the question |
| S | repeat sentence / वाक्य दोबारा | Repeat the last sentence (press twice for the one before) |
| G, number, Enter | question twelve / प्रश्न बारह | Go to a question |
| O, then A–D | options, option b / विकल्प, विकल्प ख | Read the options, then hear one again |
| M / T | marks / अंक; time left / कितना समय बचा है | Marks; time left |
| 1 / 2 / 3 | slower, normal speed, faster / धीरे, सामान्य गति, तेज | Speed |
| F / L | flag, flagged questions / चिह्नित करो, चिह्नित प्रश्न | Flag; list flagged |
| D / W | done, which are left / हो गया, कौन से बाकी हैं | Mark done; list what's left |
| V | — | Visually impaired version on or off |
| + / − and K | — | Text size; high contrast |
| hold C | — | Speak a command |
| H | help / मदद | All keys |

## How it works

```
PDF ─▶ structure.py ─▶ verbalise.py ─▶ tts.py ─▶ player.py ─▶ player.html + audio/   (main.py build)
        text layer, or     numbers, units,   indic-speak,     one offline page
        indic-ocr (Hindi   formulas, years   ≤200 chars per   with the paper,
        or scanned)        -> words;         request, cached; cues and voice
        -> sections,       indic-translit-   clips stitched   command table
        questions, marks,  erate for English per question
        VI alternatives    terms in Hindi
```

**Design decisions:**

- **Rules, not an LLM, for structure.** No question can be reworded, and every rule has a test.
- **Its own verbaliser, not the voice's defaults.** "2 H₂O" or "1919" is read the same way every time.
- **Announce, never guess.** When marks or text can't be read, the player says so instead of borrowing them from the marking scheme or the other edition.

**Details:**

- **Language** comes from the text: Devanagari letters versus Latin ones.
- **Source:** a PDF goes to OCR when its text layer is Hindi or nearly empty (a scan).
- **Workarounds for indic-speak quirks:**
  - drops text in parentheses
  - swallows a bare leading option letter
  - reads "Part C" as "Part one hundred"
  - babbles on answer lines

  These are rewritten before sending only; the screen text is unchanged.
- **Cues:** while stitching each question's audio, the start time of every sentence is recorded. The player uses these cues for captions, "repeat sentence" and single options.
- **Voice** uses [Vosk](https://alphacephei.com/vosk) (Apache-2.0) in the page, limited to a grammar of the command phrases. "Question N" goes only up to the paper's last question. A phrase maps to the keys it stands for, so voice and keyboard share one code path.
- **Caching:** every Bodhan call is cached under `outputs/cache/`. Re-running a paper only pays for what changed.

## Evaluation

`python eval/run_eval.py` writes [`eval/results.md`](eval/results.md) with no hand labels and no listening. Headline numbers from the four 2025-26 sample papers:

**Papers**

| Paper | Read from | Questions | Marks found | Audio |
| --- | --- | --- | --- | --- |
| Science (English) | text layer | 39/39 | 80/80 | 37.7 min |
| Science (Hindi) | indic-ocr | 39/39 | 63/80 (7 questions' marks lost by OCR, announced as missing) | 38.7 min |
| Social Science (English) | text layer | 38/38 | 80/80 | 27.6 min |
| Social Science (Hindi) | indic-ocr | 38/38 | 74/80 (1 question) | 29.3 min |

**Checks**

- **Marking-scheme cross-check** (marks per question against CBSE's scheme):

  | Paper | Agree | Disagree |
  | --- | --- | --- |
  | Science (English) | 39/39 | 0 |
  | Social Science (English) | 32/32 | 0 |
  | Science (Hindi) | 31 | 1 |
  | Social Science (Hindi) | 32 | 2 |

- **Pronunciation round trip** (`indic-speak` → `indic-transcribe`, word error rate): 4.8%, 3.7%, 3.1% and 4.3%. The worst questions are listed.
- **OCR against the text layer** (English papers): median character error rate 0.3% (Science) and 0.1% (Social Science).
- **Voice commands**, voiced by `indic-speak` and recognised offline by the same model and grammar as the player:

  | | Clean | White noise, 10 dB SNR | False triggers on question sentences |
  | --- | --- | --- | --- |
  | Hindi | 98% (63/64) | 91% | 6/490 |
  | English | 97% (64/66) | 88% | 1/527 |

- **Player:** headless Chrome tests cover every key, captions, the offline bundle, and two commands spoken into a fake microphone.
- **Cost:** ₹57.84 and about 150 min to build all four papers; ₹12–18 per paper. Speech is most of it.

`python eval/run_eval.py --asr` (round trip) and `--voice` (command clips) pay only for clips not yet cached.

### Tests

```bash
pytest tests/                       # offline unit tests (parser, verbaliser, speech planning, voice matcher)
pip install playwright==1.65.3      # browser tests, test only; they use the installed Google Chrome
pip install vosk==0.3.44            # voice-command evaluation, test only
```

## Limitations

- **Coverage:**
  - Diagrams, maps and graphs are not described. VI mode uses CBSE's own alternatives where the paper has them.
  - Maths beyond the verbaliser's rules (integrals, matrices) is read character by character.
  - Tables are read row by row.
  - Only the CBSE layout was tuned (4 papers). A new subject or board will need parser rules, and `report.md` shows where.
- **Hindi OCR** loses some marks (7 on Hindi Science). They are announced as missing, not filled in. One Hindi Social Science question gets wrong marks (1 instead of 3).
- **Spelling quirks:** some text-layer words arrive split ("contr ibuted") and are read that way.
- **Not judged by people:**
  - No hand-labelled structure set.
  - Audio quality is judged by a machine round trip, not by listeners.
  - Voice accuracy is measured with one synthetic voice and white noise, not students in a classroom.
  - Testing with visually impaired students is the step these numbers cannot replace.
- **A practice tool, not exam-certified.** Using it in a board exam needs the board's approval, and the paper's text is sent to Bodhan at build time.
- **The exam bundle is large.** About 90 MB of WAV per paper plus 88 MB of voice models.
- **Voice dependency:** `vosk-browser` (0.0.8) has not been updated since 2022. Voice also needs Python on the exam laptop to serve the page locally.
