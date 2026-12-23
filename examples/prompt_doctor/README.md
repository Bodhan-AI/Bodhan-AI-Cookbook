# Prompt Doctor

Check that the prompts an Indic voice bot is about to say on a phone line survive being heard, and
fix the ones that do not.

A prompt sheet is the list of sentences a bot will speak: an EMI reminder, a delivery update, an
appointment confirmation. Prompt Doctor speaks each one with `indic-speak`, transcribes the audio
back with `indic-transcribe`, and checks whether the facts a caller must hear (amount, date, ID)
are still in the transcript. It writes a report with the audio and the transcript of every prompt,
so a reviewer can hear what the caller will hear.

## The problem this found

Prompts written the way most teams write them, with digits inside a native-script sentence, fail
the check in Hindi, Tamil and Kannada. The voice reads the digits in English inside the Indic
sentence, and reads an identifier as one large number instead of digit by digit:

| said | heard |
| --- | --- |
| आपका ईएमआई **4,250** रुपये **15** दिसंबर को देय है, लोन आईडी **DL-88231** | आपका ई एम आई **फोर थाउज़ेंड टू हंड्रेड एंड फिफ्टी** रुपये **फिफ्टीन** दिसंबर को देय है, लोन आई डी **डी एल एटी एट थाउज़ेंड टू हंड्रेड एंड थर्टी वन** |

The amount is spoken in English, and `DL-88231` is spoken as "eighty-eight thousand two hundred
and thirty-one", so a caller who repeats the ID back will read a different number. Writing the
numbers as words in the target language fixes it: the same three prompts score 100% on entity
recall (see [A real run](#a-real-run)).

## Setup

Python 3.10+ and `ffmpeg` on your `PATH` (used to resample the generated audio to the 16 kHz mono
WAV that transcription expects).

```bash
cd examples/prompt_doctor
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                 # add your two Bodhan keys
```

Two keys from [console.bodhan.ai](https://console.bodhan.ai/): one for `indic-speak`, one for
`indic-transcribe`. Keys are issued per model.

## Run

```bash
python prompt_doctor.py check --sheet sample_data/prompts.json --out outputs/check
```

```text
hi_emi_reminder          text    recall=0%   similarity=0.6   missing=['amount 4250', 'date 15 December', 'loan ID 88231']
hi_emi_reminder          spoken  recall=100% similarity=0.986 missing=-
ta_emi_reminder          text    recall=0%   similarity=0.546 missing=['amount 4250', 'date 15 December', 'loan ID 88231']
ta_emi_reminder          spoken  recall=100% similarity=1.0   missing=-
kn_payment_due           text    recall=0%   similarity=0.54  missing=['amount 4250', 'date 15 December', 'loan ID 88231']
kn_payment_due           spoken  recall=100% similarity=0.987 missing=-
estimated Bodhan spend: Rs 0.5565
```

`outputs/check/report.md` holds the table plus what was heard for every prompt, and
`outputs/check/` holds the audio (`<id>_<variant>.wav`) and transcripts (`.txt`).

The mechanical rewrites:

```bash
python prompt_doctor.py fix --sheet sample_data/prompts.json --out outputs/fixed
```

`fix` spaces identifiers (`DL-88231` becomes `D L 8 8 2 3 1`, which the voice reads digit by
digit), splits prompts that exceed the speech limit at sentence ends, and lists the digits it
leaves for you to write out as words. It writes `prompts.fixed.json` and `fixes.md`; the words
themselves are your call, and the `spoken` variant in the sheet is where you check them.

## How it works

1. Read the sheet: each prompt has `id`, `lang`, `voice`, optional `style`, the `text` the bot
   says, an optional `spoken` rewrite to compare against it, and `expect`, the list of facts a
   caller must hear with the spellings that count as heard.
2. Speak the prompt with `indic-speak` (about 220 characters per request, so longer prompts are
   split at sentence ends and the WAV frames joined), then resample to 16 kHz mono.
3. Transcribe the audio with `indic-transcribe`, in the same language.
4. Score each `expect` entry as found or missing. Matching folds Indic digits to ASCII and drops
   punctuation and spacing, so a difference in spacing does not decide the result. A fact spoken
   in English inside an Indic sentence does not count as heard, which is the point.
5. Report entity recall, a text similarity score, the transcript and the audio for every variant.

`expect` carries the spellings because "heard" is a judgement about the language, not a number:
the sheet is where the author says which renderings are acceptable.

## A real run

The numbers above come from a run on 11 December 2026 with the sheet in `sample_data/prompts.json`
(three prompts, two variants each, voices Amit for Hindi, Arun for Tamil, Adarsh for Kannada, style
`Customer Care`). Total Bodhan spend for the whole run: Rs 0.5565. The transcripts are in
[evidence/run-2026-12-11.md](evidence/run-2026-12-11.md).

Two honest notes from building this:

- The failure is not the style setting. It reproduces with `style` set to `Customer Care` and with
  no style at all.
- The fix is not perfect. In an earlier run of the Tamil `spoken` variant, transcription dropped
  one of the two repeated digits in the ID, so a sheet can pass today and fail tomorrow. That is
  the reason to run the check in CI rather than once.

## Cost

Bodhan publishes Rs 6 per 10,000 input characters for `indic-speak` and Rs 0.10 per audio minute
for `indic-transcribe` ([pricing](https://console.bodhan.ai/pricing)). A prompt of about 120
characters costs roughly Rs 0.08 to speak and check, so a sheet of 20 prompts across three voices
is under Rs 5. The report prints its own estimate. Any planner or application code you run around
this is not included in that number.

## Limitations

- The check is a text-to-speech to speech-to-text round trip on the vendor's own models. It shows
  that the pipeline is fragile in a specific place; it is not a human-listener test, and a pass
  does not prove a person understood it.
- Only `indic-speak` voices can be checked, and only the languages those voices cover.
- `expect` needs the spellings the author will accept. The tool does not generate number words for
  you, in any language.
- Audio is written to the output directory, which is git-ignored. Nothing is uploaded anywhere
  except to the Bodhan API.

## Files

```text
prompt_doctor.py            the CLI (check, fix)
sample_data/prompts.json    three prompts, digits and words variants
tests/                      offline tests for the matching and fix logic
evidence/                   transcripts from the run quoted above
outputs/                    generated audio, transcripts and reports (git-ignored)
```
