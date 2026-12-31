# What time is the lab?

> Test whether someone hearing a translated announcement can identify the event and decide when to go.

**Bodhan models:** `indic-transcribe`, `indic-translate`, `indic-speak`<br>
**Languages:** Hinglish → English<br>
**Format:** Python CLI and an offline listening page

## What it does

Both of these notices mention three and four in the same order. Moving *nahi* (“not”) changes the answer.

| Notice | Spoken line | Intended arrival |
|---|---|---|
| A | Lab teen baje **nahi**, chaar baje hai. | 4 pm |
| B | Lab teen baje hai, chaar baje **nahi**. | 3 pm |

This companion to the [Voice Notice Translator](../voice_notice_translator/) turns the pair into a listening test. Save the English audio, optionally change one word in both transcripts, then compare how two groups respond. [Hear the four pilot clips](https://init0-lux.github.io/bodhan-labs/) before trying your own, but keep the demo away from prospective listeners.

## Setup

Use Python 3.10+ and a browser. Run all commands from the recipe directory after setup.

```bash
cd examples/voice_notice_evaluation
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

### 1. Check the scoring offline

```bash
python app.py demo
python -m unittest -v
```

The demo uses **synthetic answers**. Picking the last number gets one hour right and fails the pair. Following the correction gets both right even in reversed playback order. The tests mock every API request.

<details>
<summary>Optional offline rehearsal with synthetic English audio</summary>

With eSpeak NG installed and the virtual environment active, run this in a POSIX shell. The rehearsal uses its own temporary directory and no API calls.

```bash
practice=$(mktemp -d)
cp app.py study.py listener.html "$practice/"
(
  cd "$practice" || exit 1
  mkdir -p outputs/original
  espeak-ng -v en-us -s 146 -w outputs/original/A.wav "The lab isn't at three. It's at four."
  espeak-ng -v en-us -s 146 -w outputs/original/B.wav "The lab is at three. Not at four."
  python app.py prepare --listeners 2
  echo "$PWD/outputs/send/listen-01.html"
)
```

Open the printed path in a browser and download your answers. These practice clips are unrelated to the Bodhan outputs.

</details>

### 2. Prepare the inputs and run Bodhan

Use two reviewed recordings of the lines above, saved as `sample_data/A.wav` and `sample_data/B.wav` (mono PCM16, up to 30 seconds each). Obtain permission to upload them. Alternatively, use [eSpeak NG](https://github.com/espeak-ng/espeak-ng) to make synthetic inputs locally in an empty sample directory.

```bash
espeak-ng -v hi -s 146 -w sample_data/A.wav 'लैब तीन बजे नहीं, चार बजे है।'
espeak-ng -v hi -s 146 -w sample_data/B.wav 'लैब तीन बजे है, चार बजे नहीं।'
```

Listen to both files first. Synthetic speech may produce different transcripts. Copy `.env.example` to `.env` and fill in the three model keys from the [console](https://console.bodhan.ai/). If one key covers all models, set only `BODHAN_API_KEY`. Keep keys, recordings, assignments and answers private.

```bash
python app.py run --allow-api
```

This sends both recordings to Bodhan and uses six paid requests. Inspect `outputs/original/{A,B}.json` and the matching WAVs. Check the event and intended hour at each stage before inviting anyone.

### 3. Optionally isolate a transcription error

In our pilot, both transcripts contained लाभ (gain) in place of लैब (lab). If you find that mismatch in both files, try this edit.

```bash
python app.py replay --replace लाभ लैब --allow-api
```

The command checks for one exact match in each transcript before making four paid requests. It keeps the originals and writes a separate pair under `outputs/replay/`. Skip this step if the transcripts are already correct. For a different error, supply the two words after `--replace`.

### 4. Collect decisions

```bash
python app.py prepare --listeners 8
```

Give each consenting listener a different `outputs/send/listen-*.html` file. Keep `outputs/assignments.json` with the organizer. A listener opens the file in a browser, plays each announcement, describes the event and chooses an hour or **Ask first**. The page sends nothing over the network. Ask them to return one downloaded JSON file, then put the files in `outputs/returns/`.

```bash
python app.py score
```

Check the return count. Missing files stay unscored. Duplicate IDs, unknown IDs and incomplete pairs stop scoring. Keep each study together. To start over, move everything inside `outputs/` except `.gitkeep` to a private location outside the repository.

## How it works

1. [app.py](app.py) transcribes with the Hindi hint, translates via the [chat route](https://console.bodhan.ai/api-docs/) and speaks English with Amit. The replay reuses the transcripts and keeps the translation and voice settings fixed.
2. [study.py](study.py) shuffles assignments in balanced blocks. Each person hears one version of both notices, either A then B or B then A. Use a multiple of four listeners with a replay or an even number without one.
3. The scorer reports counts for each notice and group. A joint hit requires an explicit “lab” or “laboratory” mention and the intended source hour. A pair passes only with two joint hits. Asking for clarification can be sensible, so it counts separately from a wrong hour.

## What happened in the pilot?

After the one-word edit, A still contained नहीं in Hindi. The English translation already asked “three o'clock **or** four o'clock” before speech synthesis. Checking only the numbers would have missed the change.

| Version | Listeners | Answers | Named lab | Right hour | Wrong hour | Ask first | Lab + right hour |
|---|---:|---:|---:|---:|---:|---:|---:|
| Original | 4 | 8 | 0 | 5 | 3 | 0 | 0 |
| One-word edit | 4 | 8 | 6 | 0 | 0 | 8 | 0 |

## Limitations

- The [pilot](https://github.com/init0-lux/bodhan-labs/tree/main/study) used one speaker, two recordings and eight friends. Each listener answered twice. Different groups heard each version, so the counts cannot isolate the effect of the edit or measure general accuracy.
- The pilot used a single pass of blinded, AI-assisted event coding. The simpler literal word check here reproduced the lab counts. It can miss paraphrases or count a denial such as “no lab”. Review ambiguous answers before drawing conclusions.
- Check [pricing](https://console.bodhan.ai/) before live runs. On a rate or credit limit, stop, check usage and wait before trying again. There are no automatic retries. Restarting a run can incur charges again.
