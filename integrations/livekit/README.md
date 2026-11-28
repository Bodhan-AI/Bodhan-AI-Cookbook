# Bodhan with LiveKit Agents

A real-time voice agent in Indian languages, built on [LiveKit Agents](https://docs.livekit.io/agents/). The user talks in a LiveKit room. `indic-transcribe` turns their speech into text, a companion LLM writes a reply, and `indic-speak` speaks it back.

| Stage | Component |
|---|---|
| Speech to text | stock `openai.STT` from `livekit-plugins-openai`, pointed at `https://api.bodhan.ai/v1` |
| Reply | any OpenAI-compatible LLM through `openai.LLM` (tested with Gemma 4 on OpenRouter) |
| Text to speech | `BodhanTTS` from [`bodhan_tts.py`](bodhan_tts.py) |
| Turn detection | Silero voice-activity detection |

## Setup

You need Python 3.10+ (tested on 3.12), a Bodhan API key, an LLM key, and a LiveKit server.

```bash
cd integrations/livekit
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`:

| Variable | What it is |
|---|---|
| `BODHAN_API_KEY` | Your key from [console.bodhan.ai](https://console.bodhan.ai). Bodhan keys are per model; set `BODHAN_TRANSCRIBE_KEY` and `BODHAN_SPEAK_KEY` to use separate ones. |
| `BODHAN_LANGUAGE` | Language code for STT, TTS and the reply, e.g. `hi`, `ta`, `bn`. Default `hi`. |
| `BODHAN_VOICE` | A voice name from the table below. Default `Kavya`. |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | Your LiveKit server. |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | Any OpenAI-compatible chat endpoint. |

For the LiveKit server, either create a free project on [LiveKit Cloud](https://cloud.livekit.io) and copy its URL and keys, or run one locally:

```bash
docker run --rm --network host livekit/livekit-server:v1.9.1 --dev --bind 127.0.0.1 --node-ip 127.0.0.1
```

The local dev server uses `LIVEKIT_URL=ws://127.0.0.1:7880`, `LIVEKIT_API_KEY=devkey` and `LIVEKIT_API_SECRET=secret`.

## Run

```bash
python agent.py dev
```

The agent registers with your LiveKit server and joins any new room. To talk to it, open the [LiveKit Agents Playground](https://agents-playground.livekit.io):

- **LiveKit Cloud:** sign in and pick your project.
- **Local server:** choose manual connection, enter `ws://127.0.0.1:7880`, and paste a token from:

  ```bash
  python -c "from livekit import api; print(api.AccessToken('devkey', 'secret').with_identity('me').with_grants(api.VideoGrants(room_join=True, room='bodhan-demo')).to_jwt())"
  ```

Allow the microphone, and the agent greets you in the configured language.

To switch language, change two variables, for example `BODHAN_LANGUAGE=ta` and `BODHAN_VOICE=Anitha`.

## How it works

[`agent.py`](agent.py) builds one `AgentSession`:

```python
AgentSession(
    stt=openai.STT(model="indic-transcribe", language=LANGUAGE, base_url=BODHAN_BASE_URL,
                   api_key=..., use_realtime=False),
    llm=openai.LLM(model=..., base_url=..., api_key=...),
    tts=BodhanTTS(voice=VOICE, language=LANGUAGE),
    vad=silero.VAD.load(),
)
```

- **Speech to text works with the stock plugin.** Bodhan's `/v1/audio/transcriptions` is OpenAI-compatible. Set `use_realtime=False`, because Bodhan has no streaming transcription. LiveKit then sends each finished user turn as a single request.
- **Text to speech needs `BodhanTTS`.** The stock `openai.TTS` crashes with `InvalidDataError` and `I/O operation on closed file`. Bodhan's `/v1/audio/speech` returns WAV audio but labels it `Content-Type: audio/mpeg`, and the plugin decodes by that header. Setting `response_format="wav"` does not help.

  `BodhanTTS` is a small `tts.TTS` subclass that:
  - always decodes the response as WAV;
  - builds the required `instructions` JSON (`{"lang": ..., "style": ...}`);
  - rejects unsupported languages before calling;
  - tells LiveKit which errors are worth retrying. Rate limits (`429`) and gateway errors (`502`+) are retried. Bodhan's generic `500`, which it returns for a wrong voice name, is not.

To use it in your own agent, copy `bodhan_tts.py` into your project, then:

```python
from bodhan_tts import BodhanTTS

tts = BodhanTTS(voice="Anitha", language="ta", style="Customer Care")
```

`style` is optional. Options: `AIR style news`, `Customer Care`, `TV style news`, `advertisements`, `anger`, `children's stories`, `disgust`, `educational lecture`, `fear`, `happy`, `news`, `sad`, `single person narration audiobook`, `surprise`.

### Voices

Any voice can read any language; these are the voices recorded in each one. Names are case-sensitive.

| Language | Female | Male | Language | Female | Male |
|---|---|---|---|---|---|
| `as` Assamese | Prastuti | Ankur | `mai` Maithili | Vaidehi | Madhukar |
| `bn` Bengali | Ishita | Sourav | `ml` Malayalam | Lakshmi | Kiran |
| `brx` Bodo | Gwrbw | Sansuma | `mni` Manipuri | Thoibi | Chaoba |
| `doi` Dogri | Preeti | Sham | `mr` Marathi | Anagha | Chinmay |
| `gu` Gujarati | Dhara | Parth | `ne` Nepali | Srijana | Sagar |
| `hi` Hindi | Kavya, Suhani | Amit | `or` Odia | Itishree | Akash |
| `kn` Kannada | Deepika | Adarsh | `pa` Punjabi | Kaur | Manpreet |
| `kok` Konkani | Anjali | Sandeep | `sa` Sanskrit | Bharati | Aryaman |
| `ks` Kashmiri | Zoon | Ishfaq | `sat` Santali | Phulmani | Sibu |
| `sd` Sindhi | Moomal | Rano | `ta` Tamil | Anitha | Arun |
| `te` Telugu | Sravani | Vamsi | `ur` Urdu | Saba | Zaid |

`en` (English) is also supported. See the [API reference](https://console.bodhan.ai/api-docs/#text-to-speech-api) for the full list.

## Latency

Measured with `livekit-agents` 1.9.0 on a local LiveKit server, Gemma 4 on OpenRouter, in a three-question Hindi conversation. Figures are from LiveKit's per-turn metrics.

| Stage | Measured |
|---|---|
| End of user turn (silence wait + STT) | 1.0–2.5 s |
| Bodhan STT per turn | 0.3–0.55 s |
| LLM time to first token | 0.4–0.6 s |
| Bodhan TTS time to first audio | 1.8–2.0 s for 29 characters, 6.1 s for 77 characters |
| End-to-end, user stops → agent speaks | 4.3–4.5 s for short replies, 8.0 s for a 77-character reply |

Text to speech is the bottleneck. Bodhan returns audio only after the whole clip is ready, which takes about 0.9× the clip's length. The agent's instructions therefore ask for one or two short sentences. LiveKit sends the reply to TTS one sentence at a time, so the first sentence's length decides when the agent starts speaking.

## Known limits

- **No streaming.** STT gives no interim transcripts, and TTS gives no audio until the clip is complete.
- **About 30 seconds per request,** for both transcription and speech. Short conversational turns stay well under it.
- **TTS rate limit.** Live testing hit `429 Maximum rate limit reached for the model` after about nine requests in a minute. LiveKit retries with backoff, but a fast back-and-forth or long multi-sentence replies can run into it.
- **No punctuation in transcripts.** The LLM copes, but logs read as run-on text.
- **Silence or noise sent to STT produces invented text** in random scripts. Silero VAD only forwards speech, so the agent avoids this; keep VAD on.
- **A pause mid-question can split it into two turns.** The agent then starts answering, gets interrupted by the rest of the question, and answers again. Raising the end-of-turn delay reduces this at the cost of latency.
- **Wrong voice names fail with a generic `500`.** The error doesn't say what was wrong, so check the spelling and case against the table above.
