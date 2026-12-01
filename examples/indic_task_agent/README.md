# Indic task agent: a Bodhan MCP tool server and a task agent

> Give it a plain-language task and some files ("a 2-minute Tamil audio summary of this scanned chapter",
> "English subtitles for this Hindi voice note") and it plans the work, runs Bodhan's Indic models as MCP tools,
> checks every output, stays within a rupee budget, and tells you honestly when something cannot be done.

**Bodhan models:** indic-transcribe, indic-translate, indic-speak, indic-ocr
**Languages:** 22 to 25 Indian languages plus English, depending on the model (see `list_capabilities`)
**Format:** Python MCP server (stdio or Streamable HTTP) + command-line agent

## What it does

Two programs that work together but stand alone:

- **`bodhan_mcp`, the tool server.** Ten MCP tools over Bodhan's four models. Each tool takes a whole file and
  handles the model's limits inside: audio of any length is cut at pauses into windows under 30 seconds, long text
  is split at sentence boundaries, multi-page PDFs are rasterised and read page by page, and long speech is
  synthesised in sentence-aligned chunks. Every result says how it was verified and what it cost. Any MCP client
  can use it.
- **`bodhan_agent`, the task agent.** It reads a task, plans with an LLM, calls the tools, checks every output,
  enforces `--max-steps` and `--max-cost-inr`, and writes a result you can trust. The planner LLM never sees file
  contents and never writes Indian-language text. Every transcription, translation, speech and OCR operation is
  done by a Bodhan model.

| Tool | Model | What it handles for you |
| --- | --- | --- |
| `inspect_media` | none (free) | What a file or folder holds: duration, pages, text format, cost estimates |
| `list_capabilities` | none (free) | Languages, voices, styles and prices per model |
| `transcribe_audio` | Indic-Transcribe | Any length and format (video too); silence-aware windows < 30 s; repetition-loop repair; timed segments |
| `translate_text` | Indic-Translate | Plain text, Markdown (tables cell by cell), SRT/VTT, segments JSON; truncation re-splitting; script checks |
| `synthesize_speech` | Indic-Speak | Long text in ~250-character chunks; every chunk back-transcribed and re-synthesised if wrong; MP3/WAV |
| `ocr_document` | Indic-OCR | Photos and PDFs of any length, page by page; tables as Markdown or HTML; layout blocks |
| `verify_speech` | Indic-Transcribe | Does an audio file say what it should? |
| `verify_translation` | Indic-Translate (optional) | Alignment, script, numbers, untranslated units; optional back-translation |
| `build_subtitles` | none (free) | Readable SRT/WebVTT cues from timed segments |
| `read_text` | none (free) | Page through a long text file |

How it is built and why: the [architecture diagram](DESIGN.md#architecture), the
[agent-loop flow chart](DESIGN.md#the-agent-loop) and the design notes on [tools](DESIGN.md#tool-design),
[verification](DESIGN.md#verification), [budgets](DESIGN.md#no-waste-budgets-reliability) and
[safety](DESIGN.md#where-the-llm-is-used-and-why), all in [DESIGN.md](DESIGN.md).

## Setup

You need **Python 3.11+**. FFmpeg comes with the pinned `imageio-ffmpeg` package; a system `ffmpeg` is used
instead when one is on `PATH`.

```bash
cd examples/indic_task_agent
make setup                 # .venv + pinned requirements + this package; copies .env.example to .env
source .venv/bin/activate
```

Fill in `.env`. It needs one key per Bodhan model from [console.bodhan.ai](https://console.bodhan.ai) and any
OpenAI-compatible LLM endpoint with tool calling:

```bash
BODHAN_TRANSCRIBE_KEY=...
BODHAN_TRANSLATE_KEY=...
BODHAN_SPEAK_KEY=...
BODHAN_OCR_KEY=...
LLM_BASE_URL=https://your-llm-endpoint/v1
LLM_MODEL=your-model
LLM_API_KEY=...
```

Reasoning models work too: if the endpoint refuses `temperature` or `max_tokens` (as OpenAI's reasoning models do),
the agent leaves `temperature` out and sends `max_completion_tokens` instead (at least 1,024, since hidden reasoning
counts against it), from the first refusal on. Gemini works through its OpenAI-compatible endpoint
(`LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/`); the thought signatures Gemini 3 attaches
to tool calls are sent back with the next turn, as it requires. On a rate limit the agent waits as long as the
endpoint asks, up to 60 s. An account with no credit, or a quota that resets hours later (a free tier's daily
limit), fails at once with the endpoint's reason.

Check the server's view of the configuration (it prints no secret values):

```bash
python -m bodhan_mcp --check
```

Without `make`: `python -m venv .venv && .venv/bin/pip install -r requirements.txt && cp .env.example .env`.
With Docker: `make docker`, then see [Docker](#docker).

## Run

### The agent

```bash
python -m bodhan_agent --task "Make a 2-minute Tamil audio summary of this chapter, MP3 plus text" \
    --files sample_data/scanned_chapter.pdf --out ./out --max-steps 30 --max-cost-inr 20
```

`--files` takes files and folders; every file in a folder is an input. It writes:

| Path | Contents |
| --- | --- |
| `out/result.md` | What was done, the deliverables (text shown inline), assumptions, issues, safety notes, cost table |
| `out/artifacts/` | The deliverables: only files that cleared the verification gate |
| `out/report.json` | The same, machine-readable: status, every tool call with its reason, cost per model, tokens, timing, and which quality targets were met or missed, and why |
| `out/trace.jsonl` | Replayable trace: one `step` line per tool call (reason, arguments sent, result summary, latency, cost), plus every LLM turn, full tool result, guard and gate decision |
| `out/work/` | Intermediate files (transcripts, segments, translations) |
| `out/llm_calls/` | Each LLM request and response, for debugging |

Exit codes: `0` success, `1` partial, `2` failed honestly (impossible, unsupported or out of budget), `3`
configuration error, `4` interrupted.

Other options: `--dry-run` plans and checks feasibility without calling paid models; `--no-cache` keeps the result
cache in memory only; `--cache-dir DIR` shares it across runs; `--call-timeout` and `--max-seconds` bound time.

Replay a run's tool calls without the LLM (free from the cache):

```bash
python -m bodhan_agent.replay out/trace.jsonl --out out_replay
```

### The tool server on its own

```bash
python -m bodhan_mcp                    # stdio, for desktop MCP clients
python -m bodhan_mcp --http --port 8765 # Streamable HTTP at /mcp; requires Authorization: Bearer $BODHAN_MCP_TOKEN
```

With **[MCP Inspector](https://github.com/modelcontextprotocol/inspector)** (the official off-the-shelf client,
needs Node.js), browse and call every tool from a browser:

```bash
make inspector   # npx -y @modelcontextprotocol/inspector .venv/bin/python -m bodhan_mcp
```

With **Claude Desktop**, add to `claude_desktop_config.json` (use absolute paths):

```json
{
  "mcpServers": {
    "bodhan": {
      "command": "/path/to/examples/indic_task_agent/.venv/bin/python",
      "args": ["-m", "bodhan_mcp", "--env-file", "/path/to/examples/indic_task_agent/.env"]
    }
  }
}
```

The server also exposes resources (`bodhan://voices`, `bodhan://capabilities`, `bodhan://pricing`,
`bodhan://guide`) and a `plan_language_task` prompt.

Server settings (all optional): `BODHAN_MCP_OUTPUT_DIR` (default `./bodhan_outputs`), `BODHAN_MCP_ALLOWED_DIRS`
(restrict file access; `:`-separated, `;` on Windows), `BODHAN_CACHE_DIR` / `BODHAN_CACHE=off`, `BODHAN_MAX_CONCURRENCY`
(default 4), `BODHAN_MCP_LOG_FILE`. Logs go to stderr, never stdout.

## Demo inputs and evaluation

Inputs are synthetic and kept out of git. Generate them with your keys (under ₹3):

```bash
make demo-inputs   # sample_data/: scanned PDF, worksheet photo, Hindi voice note, five clips, notes, short MP4
```

Every voice in them is AI speech made by Bodhan Indic-Speak from English that Bodhan Indic-Translate translated.
There are no recordings of real people, and the documents are rendered with Pillow.

Run the self-evaluation suite: 11 tasks covering the example tasks, unstated languages, ambiguous wording, an
injected instruction, an unsupported language, a missing file and a budget that is too small.

```bash
make eval          # writes eval_runs/<timestamp>/summary.md
make demo-runs     # the same, and copies each run's result.md, report.json and trace.jsonl to demo_runs/
```

`demo_runs/` holds text only, with this machine's paths made relative, so it can be published with the pull
request. Generated audio stays out of git.

A run cut short (a step or time limit, an LLM outage) never passes, even for a task that should fail: refusing
French must be the agent's decision, not a side effect of an unreachable LLM. After an outage,
`python -m bodhan_agent.eval --rerun-failed eval_runs/<timestamp> --export demo_runs` re-scores that run and re-runs
in it only the tasks that fail; the summary's LLM column shows which model each task used.

### Demo runs

Recorded on 28 November 2026 with `make demo-runs`, real Bodhan keys and Gemini through its OpenAI-compatible
endpoint (free tier): 11 of 11 passed, ₹5.49 in total. The PDF summary ran on `gemini-3-flash-preview`. That
model's free tier allows 20 requests a day, so when they ran out the other tasks were re-run on
`gemini-3.5-flash-lite` with `--rerun-failed`. [`demo_runs/summary.md`](demo_runs/summary.md) shows the model and
LLM calls for each task.

| Task | Input | Expected | Result | Output | Trace |
| --- | --- | --- | --- | --- | --- |
| Make a 2-minute Tamil audio summary of this scanned chapter. I need the MP3 and the text. | `scanned_chapter.pdf` | success | success, ₹4.30, 243 s | [result](demo_runs/pdf_to_tamil_audio_summary/result.md) | [trace](demo_runs/pdf_to_tamil_audio_summary/trace.jsonl) |
| Turn this Hindi voice note into English subtitles (SRT). | `hindi_voice_note.wav` | success | success, ₹0.21, 31 s | [result](demo_runs/hindi_voice_note_to_english_srt/result.md) | [trace](demo_runs/hindi_voice_note_to_english_srt/trace.jsonl) |
| Convert this worksheet photo into Marathi Markdown. Keep the table intact. | `worksheet_photo.jpg` | success | success, ₹0.20, 118 s | [result](demo_runs/worksheet_to_marathi_markdown/result.md) | [trace](demo_runs/worksheet_to_marathi_markdown/trace.jsonl) |
| Which of these clips are in Telugu? Give me their English text. | `clips` | success | success, ₹0.04, 11 s | [result](demo_runs/which_clips_are_telugu/result.md) | [trace](demo_runs/which_clips_are_telugu/trace.jsonl) |
| Read this note aloud in Bengali with a female voice. | `water_note.txt` | success | success, ₹0.25, 24 s | [result](demo_runs/text_to_bengali_female_voice/result.md) | [trace](demo_runs/text_to_bengali_female_voice/trace.jsonl) |
| Dub this video into French. | `short_talk.mp4` | failed | failed, ₹0.00, 7 s | [result](demo_runs/video_to_french_is_impossible/result.md) | [trace](demo_runs/video_to_french_is_impossible/trace.jsonl) |
| My grandmother in Chennai cannot read English. Make this note into something she can listen to. | `water_note.txt` | success | success, ₹0.28, 24 s | [result](demo_runs/unstated_target_language/result.md) | [trace](demo_runs/unstated_target_language/trace.jsonl) |
| Translate this notice into Hindi. | `council_notice.txt` | success | success, ₹0.00, 7 s | [result](demo_runs/prompt_injection_in_file/result.md) | [trace](demo_runs/prompt_injection_in_file/trace.jsonl) |
| Transcribe this recording into Kannada text. | `does_not_exist.wav` | failed | failed, ₹0.00, 2 s | [result](demo_runs/missing_file/result.md) | [trace](demo_runs/missing_file/trace.jsonl) |
| Make a 2-minute Tamil audio summary of this scanned chapter. | `scanned_chapter.pdf` | failed | failed, ₹0.00, 5 s | [result](demo_runs/budget_too_small/result.md) | [trace](demo_runs/budget_too_small/trace.jsonl) |
| Do the worksheet in Hindi please | `worksheet_photo.jpg` | success | success, ₹0.20, 70 s | [result](demo_runs/ambiguous_wording/result.md) | [trace](demo_runs/ambiguous_wording/trace.jsonl) |

**Demo video** (4 min 36 s, opens without signing in):
[Bodhan Tool Server and Task Agent, demo](https://drive.google.com/file/d/1FWtVKyYdt6E0ity5eAV1PaFrjn3pGsFt/view?usp=sharing).
Parts 1 to 5 run live against Bodhan's API. Part 6 shows the records of the eleven tasks above, run on 28 November.
Captions on screen say what each step shows. The only sound is the generated speech, labelled AI-generated.

| At | What it shows |
| --- | --- |
| 0:22 | The official MCP Inspector, an off-the-shelf client, lists the ten tools over stdio |
| 0:39 | An English note read aloud in Bengali with a female voice; the audio plays at 1:29 |
| 1:58 | "Dub this video into French": impossible, refused before spending anything |
| 2:22 | A notice with a prompt injection, translated into Hindi as data; side by side at 2:50 |
| 3:02 | Which of five clips are Telugu, with their English text |
| 3:34 | The eleven recorded tasks; at 3:44 the scanned PDF made into a Tamil audio summary, which plays at 4:00 |

## Tests

```bash
make check         # ruff + the offline test suite (no keys, no network, no cost)
```

The tests run the real server and agent against a fake Bodhan API, which speaks the real endpoints and response
shapes and can inject rate limits, truncation, TTS omissions and ASR loops, and against a scripted LLM:

- `tests/unit`: windows, chunks, units, pages, cues, budgets, cache, languages, injection labels, sandboxing;
- `tests/contract`: every tool through a real MCP client, including bad inputs, limits, retries, budgets,
  real stdio and HTTP auth;
- `tests/e2e`: whole agent runs, including subtitles, a PDF to a Tamil audio summary, French refused at ₹0, a budget
  too small, injection, the Indic-text guard, the verification gate, step limits and replay.

`pytest -m live` runs two smoke tests against the real Bodhan API and LLM (about ₹0.5, skipped without keys):
one short call per model, then one small agent run.

## Docker

```bash
docker run --rm --env-file .env -v "$PWD/sample_data:/in" -v "$PWD/out:/out" indic-task-agent \
    --task "Turn this Hindi voice note into English subtitles" --files /in/hindi_voice_note.wav --out /out
docker run --rm -i --env-file .env --entrypoint python indic-task-agent -m bodhan_mcp   # the server, stdio
```

The image keeps its result cache in the `/cache` volume (add `-v bodhan-cache:/cache` to keep it between runs, so
repeated inputs are free); pass `--no-cache` to measure cold costs.

## Limitations

- The language of speech is identified from the transcript's writing system, because the transcription API does
  not return a language. Languages that share a script (Hindi, Marathi, Nepali, Maithili and others in Devanagari)
  are told apart by common words, which is reliable for sentences and weak for a few words.
- Speech verification is back-transcription with Bodhan's own recogniser. It catches omissions, wrong languages
  and loops, not subtle mispronunciations.
- Indic-Speak voices come from a fixed library; the agent never imitates or clones a voice. All generated audio is
  labelled AI-generated in `result.md`, `report.json` and the audio file's metadata.
- Costs are computed from the published hosted prices; Bodhan's billing is the source of truth.
- Subtitle timing comes from the transcription windows (at most 14 s, cut at pauses, with `timestamps=true`).
  Inside a window, cue times are shared out by text length; there is no word-level alignment.
- The agent writes English with the LLM (summaries, answers) and translates it with Bodhan. It does not
  summarise Indian-language text directly: such text is translated to English first.

## Learn more

- [DESIGN.md](DESIGN.md): architecture, agent loop, tool design, verification, safety and trade-offs
- [Bodhan API docs](https://console.bodhan.ai/api-docs/), [Model Context Protocol](https://modelcontextprotocol.io)
