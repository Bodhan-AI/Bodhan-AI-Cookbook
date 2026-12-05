# Bodhan with Pipecat

[Pipecat](https://github.com/pipecat-ai/pipecat) is an open-source Python framework for real-time voice agents. Two community-maintained packages plug Bodhan's speech models into it:

| Package | Pipecat service | Bodhan model |
|---|---|---|
| [`pipecat-bodhan-stt`](https://github.com/Shridhar7-8/pipecat-bodhan-stt) | `BodhanSTTService` | `indic-transcribe`: English and 24 Indian languages |
| [`pipecat-bodhan-tts`](https://github.com/Shridhar7-8/pipecat-bodhan-tts) | `BodhanHttpTTSService` | `indic-speak`: English and 22 Indian languages, 45 voices, 14 styles |

This guide has two parts:

- [`pipecat.ipynb`](pipecat.ipynb) runs each service in a small Pipecat pipeline, with no microphone: it transcribes the repository's Hindi sample clip, then speaks a Hindi sentence and saves it as a WAV file.
- [`bodhan_voice_bot.py`](bodhan_voice_bot.py) is a complete Hindi voice agent you talk to in the browser. Bodhan transcribes you, an LLM writes the reply, and Bodhan speaks it.

> The packages are community-maintained, not official Bodhan AI or Pipecat products. Tested with Pipecat 1.18.0 on Python 3.11–3.13.

## Setup

```bash
pip install -r requirements.txt
```

Bodhan keys are scoped to models. Use one key that can call both `indic-transcribe` and `indic-speak`:

```bash
export BODHAN_API_KEY=<your Bodhan key>
```

or one key per model, in `BODHAN_STT_API_KEY` and `BODHAN_TTS_API_KEY`. The voice agent also needs an LLM: set `OPENAI_API_KEY`. You can put all of these in a `.env` file instead; see [`.env.example`](.env.example).

## Run

The notebook:

```bash
jupyter notebook pipecat.ipynb
```

The voice agent, then open http://localhost:7860 and talk to it:

```bash
python bodhan_voice_bot.py
```

Set `BOT_LANGUAGE=ta` and `BOT_VOICE=Anitha` to talk in Tamil.

## How it works

```
mic → VAD → BodhanSTTService → LLM → BodhanHttpTTSService → speaker
```

- **Speech to text.** `BodhanSTTService` is a Pipecat `SegmentedSTTService`. Silero VAD marks where the user starts and stops speaking. The service sends each stretch of speech as one WAV request to `POST /v1/audio/transcriptions` and pushes the transcript as a `TranscriptionFrame`. A transcript arrives after the user stops talking: Bodhan returns no interim results. Speech longer than 30 seconds is sent in 30-second pieces, and their transcripts are joined.
- **Text to speech.** Pipecat splits the LLM's reply into sentences. `BodhanHttpTTSService` sends each sentence to `POST /v1/audio/speech` and plays the 24 kHz audio. Bodhan generates a whole clip before it sends any of it, so the bot starts speaking after the first sentence is ready, not after the whole reply.
- **Settings.** Language (both services), voice and style (speech) can change mid-conversation with `STTUpdateSettingsFrame` and `TTSUpdateSettingsFrame`.
- **Errors.** A failed request becomes a Pipecat `ErrorFrame` with the HTTP status. A `401` or `403` stops the service, and a `429` is reported as a rate limit. The services don't retry.

Full parameter, language, voice and style lists are in each package's README.
