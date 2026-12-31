# Bodhan tool server and task agent

An MCP server that exposes Bodhan's four Indic models (Indic-Transcribe, Indic-Translate, Indic-Speak, Indic-OCR) as typed tools, plus a command-line task agent that plans, calls those tools, **verifies its own outputs**, enforces budgets and writes a replayable trace.

- `python -m bodhan_mcp`: the MCP server on its own (stdio), usable by any MCP client.
- `python -m bodhan_agent`: the task agent (takes `--task` and `--files`).

> All speech-to-text, translation, speech synthesis and OCR go through Bodhan models. No Whisper, Tesseract, cloud speech/vision/translate, IndicTrans2 or other fallback exists in the code. The LLM only plans and writes English.

## Architecture

```mermaid
flowchart LR
    CLI["CLI: python -m bodhan_agent"] --> AG["Task agent<br/>plan, budgets, dedup, verify, trace"]
    AG <-->|"OpenAI-compatible<br/>LLM_BASE_URL / LLM_MODEL"| LLM[("LLM planner")]
    AG <-->|"MCP over stdio"| SRV["bodhan_mcp server (FastMCP)"]
    EXT["Any MCP client"] <-->|"MCP over stdio"| SRV
    SRV --> T1["inspect_media (local, free)"]
    SRV --> T2["read_text_file (local, free)"]
    SRV --> T3["transcribe_audio"]
    SRV --> T4["translate_text"]
    SRV --> T5["synthesize_speech"]
    SRV --> T6["extract_text_ocr"]
    SRV --> T7["build_srt (local, free)"]
    SRV --> T8["write_artifact (local, free)"]
    T3 & T4 & T5 & T6 --> CL["BodhanClient<br/>cache, retries, concurrency limit, cost ledger"]
    CL --> API[("Bodhan API<br/>api.bodhan.ai/v1")]
    T3 & T5 -.-> FF["ffmpeg: chunk and merge"]
    T6 -.-> PM["pymupdf: PDF page to image"]
```

| Part | Role |
|---|---|
| `src/bodhan_mcp/server.py` | FastMCP server: eight tools with typed inputs and a declared output schema each, structured `{ok, error{code,message,hint,retryable}}` results, never crashes on bad input |
| `src/bodhan_mcp/client.py` | Bodhan HTTP client: per-model keys, SHA-256 disk cache, 3 attempts with backoff, concurrency limit 3, INR cost per call |
| `src/bodhan_mcp/media_utils.py` | ffmpeg chunking and merging, PDF rendering, text splitting, script detection, folder expansion |
| `src/bodhan_agent/agent.py` | Agent loop, cost pre-check, dedup, automatic verification, untrusted-content handling, Indian-language-text guard, final status from what really happened |
| `src/bodhan_agent/tracer.py` | `trace.jsonl`, `result.md`, `report.json` |
| `src/bodhan_agent/budget.py` | Step, cost and wall-clock budget |
| `scripts/summarize_demos.py` | Builds the demo table below from the `report.json` files in `demo_runs/` |

## Agent flow

```mermaid
flowchart TD
    S(["Start: --task, --files, --out"]) --> X["Expand folders; check files exist"]
    X -->|"missing or empty"| H1["Stop honestly: failed_missing_input / failed_empty_input"]
    X --> P["LLM plans: 'PLAN:' line + tool call"]
    P -->|"final answer"| F["Finalize"]
    P -->|"tool call"| B{"Steps or time left?"}
    B -->|"no"| H2["Halt cleanly: halted_budget_exceeded"]
    B -->|"yes"| D{"Same paid input already sent?"}
    D -->|"yes"| R["Reuse earlier result, cost 0"]
    D -->|"no"| C{"Estimated cost fits budget?"}
    C -->|"no"| H2
    C -->|"yes"| T["Call MCP tool (per-call timeout)"]
    T --> V["Verify: truncation, script, coverage, back-transcription"]
    R --> P
    V -->|"PASS or WARN"| P
    V -->|"FAIL"| RT["LLM retries once with changed settings or reports the failure"]
    RT --> P
    H1 --> F
    H2 --> F
    F --> O["Write result.md, report.json, artifacts/; trace.jsonl written per step"]
```

## Setup

Requires Python 3.11+ and ffmpeg (`apt install ffmpeg`, `brew install ffmpeg` or `winget install ffmpeg`; if missing, the pinned `imageio-ffmpeg` binary is used, but `ffprobe` from a system install is preferred).

```bash
git clone <this repo> && cd <repo>/examples/bodhan-tool-agent
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt      # pinned versions; installs this recipe in editable mode
cp .env.example .env                 # then fill in the values (never commit .env)
```

Docker alternative: `docker build -t bodhan-tool-agent .` (see the comments in the `Dockerfile` for run commands).

| Variable | Purpose |
|---|---|
| `BODHAN_TRANSCRIBE_KEY`, `BODHAN_TRANSLATE_KEY`, `BODHAN_SPEAK_KEY`, `BODHAN_OCR_KEY` | One key per Bodhan model |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | Any OpenAI-compatible endpoint with tool calling |
| `BODHAN_CALL_TIMEOUT_SEC` (optional) | Per-call timeout, default 120 |

## Run

```bash
# The task agent (--files accepts files and folders)
python -m bodhan_agent \
  --task "Make a two-minute Tamil audio summary of this chapter" \
  --files path/to/inputs/ \
  --out ./out \
  --max-steps 30 --max-cost-inr 20

# The MCP server on its own (stdio)
python -m bodhan_mcp
```

Output of one run:

```
out/
  result.md       # answer, assumptions, verification results, disclosures, quality misses, steps, artifact links
  artifacts/      # audio, subtitles, Markdown, ...
  trace.jsonl     # one line per step: plan, tool, arguments, ok, result summary, latency, cost
  report.json     # status, steps, cost, time, verification, quality_misses, assumptions, budget
```

Statuses: `completed`, `completed_with_issues` (a verification check failed, or some output exists but a tool failed at the end), `cannot_complete` (the task is impossible with these tools: unsupported language, missing or wrong file), `halted_budget_exceeded`, `failed_tool_error` (a tool failed and nothing was produced), `failed_missing_input`, `failed_empty_input`, `failed_configuration`, `failed_llm_error`, `failed_llm_timeout`, `failed_runtime_error`.

**MCP clients.** The server was exercised with the official MCP Python SDK stdio client (`mcp` 2.3.0), both by the agent and by `tests/test_e2e.py`. To use it from another client, point it at the command `python -m bodhan_mcp` with this folder as working directory.

**LLM.** Developed and demoed with `openai/gpt-oss-120b` through Groq's OpenAI-compatible API; `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY` have no built-in defaults. No provider-only features are used; `temperature` is dropped automatically if a provider rejects it. Transient LLM errors (HTTP 429 with a short wait, 5xx) are retried up to 3 times; a daily-quota error is not retried and ends the run as `failed_llm_error`.

## Tool design

| Tool | Bodhan model | Handles |
|---|---|---|
| `inspect_media` | none (free) | Type, duration, pages, image size, text script. Lets the planner decide before spending money |
| `read_text_file` | none (free) | Reads a saved text, SRT or JSON file in full |
| `transcribe_audio` | indic-transcribe | Any audio/video; cut into 28 s windows (limit 30 s) with timestamps; language optional |
| `translate_text` | indic-translate | Sentence-boundary chunks of at most 1500 chars; flags truncated chunks; `text_file` / `output_file` by reference |
| `synthesize_speech` | indic-speak | Chunks of at most 400 chars; merged with ffmpeg into the format of `output_path` (a `.mp3` is a real MP3); fixed voice library, `voice_gender` female/male; `text_file` by reference |
| `extract_text_ocr` | indic-ocr | Images, or PDFs rendered page by page (PDF text layers are never used); reports per page whether the output was cut off |
| `build_srt` | none (free) | Builds a valid `.srt` from `transcribe_audio` segments (real timestamps) or from text |
| `write_artifact` | none (free) | Saves or copies results into the run folder so later steps pass file references, never inline media |

**Granularity.** One tool per model plus four free helpers. High-level tools such as "summarise a document in Tamil audio" would hide cost and control; the planner composes `OCR -> translate -> speak` and the agent code does the parts that need no LLM (chunking, merging, cost, dedup, verification). Model limits are handled inside the tools, so callers never chunk anything.

**Typed results.** Every tool declares an output schema (visible in `tools/list`): an `ok` flag, `cost_inr`, and the fields of that tool (for example `segments` with start/end seconds for `transcribe_audio`, `details[i].truncated` for `translate_text`, `details[i].complete` for `extract_text_ocr`). Descriptions state the model limits, the price, the language codes and the error codes.

**Errors.** Every tool returns `{"ok": false, "error": {"code", "message", "hint", "retryable"}}` for bad input (missing file, wrong file type, unsupported language, empty text, unknown voice, path in `filename`) instead of raising. `tests/test_tool_errors.py` and `tests/test_tool_outputs.py` check this through an MCP client.

## Where the LLM is used

| Decision | Fallback if the LLM fails |
|---|---|
| Planning and choosing tools and arguments | Run stops with `failed_llm_error` / `failed_llm_timeout`; nothing is invented |
| Detecting an unstated language from transcripts, recording assumptions | Tools run with `language` omitted (auto) and the assumption is recorded |
| Deciding a retry after a failed verification | The failure stays in `report.json` and `result.md` |
| Writing the English summary | n/a |

Done in plain code, not by the LLM: folder expansion, chunking and merging, cost estimates, dedup, budgets, verification, tracing. The LLM never transcribes, reads images or generates speech, and never writes Indian-language text. This is enforced in code: a `text` or `content` argument containing Indian-language characters is rejected before the tool runs (the model is told to save results with `output_file` and pass them on with `text_file`), unless the characters come from the user's own task text; the final answer is checked for Indic characters and corrected. Blocked attempts are counted in `report.json` (`blocked_indic_arguments`).

## Verification, budgets, recovery, untrusted content

- **Verification (automatic, in code).** Translation: not truncated, plausible length, expected script, no repetition loop. Transcription: text present, chunk coverage, speech density, repetition. OCR: every page complete and non-empty. Speech: file readable, plausible duration, **back-transcription** compared with the input text (read from `text_file` when the text is passed by reference), AI disclosure. Results go to `report.json` (`verification`, `verification_summary`) and the "Verification Results" table in `result.md`. The thresholds are heuristics and are listed in `agent.py`.
- **Budgets.** Max steps, max INR and wall-clock limits, plus a per-call timeout. Before each paid call the cost is estimated and the call is **not made** if it would exceed the budget; the run then halts cleanly and reports what was finished.
- **No waste.** Identical paid inputs are never sent twice in a run (agent-level dedup) and are also cached on disk by the server.
- **Recovery.** Retries with exponential backoff and a concurrency limit of 3 inside the client; rate limits, timeouts and empty results are retryable, auth and exhausted credit are not. LLM rate limits are retried too (see LLM above).
- **Honest status.** The final status is derived from what happened, not from the LLM's wording: if the last call of a tool that produces deliverables failed and was not repeated successfully, the run is `completed_with_issues` (some output exists) or `failed_tool_error` / `cannot_complete` (nothing produced). The failing tools are listed in `report.json` (`unresolved_tool_failures`) and under "Quality Target Misses".
- **Untrusted content.** Tool output is wrapped in `[UNTRUSTED_TOOL_OUTPUT_*]` markers and the system prompt treats it as data. Output paths are confined to the run folder.
- **AI disclosure.** Generated speech is labelled "AI-generated audio (Bodhan Indic-Speak)" in `result.md`, `report.json` and, when possible, the file metadata.

## Demo tasks

Evidence for the demo runs (`result.md`, `report.json`, `trace.jsonl` and small text artifacts, no audio) is in `demo_runs/`. The table is generated from the `report.json` files by `python scripts/summarize_demos.py --update README.md`, so the numbers are not typed by hand. The inputs are small and reproducible, so no external input files are needed:

- `sample_doc.png` was drawn with Pillow:
  `python -c "from PIL import Image, ImageDraw; img=Image.new('RGB',(700,200),'white'); d=ImageDraw.Draw(img); d.text((30,40),'Bodhan AI Notice: Meeting starts at 10 AM in Chennai.\nPlease bring your ID card and laptop.',fill='black'); img.save('sample_doc.png')"`
- The audio inputs of the transcription demos are AI-generated speech made earlier with Bodhan Indic-Speak.

<!-- DEMO_TABLE_START -->
| Folder | Task | Status | Steps | Latency | Cost this run (INR) | Verification | Evidence |
|---|---|---|---|---|---|---|---|
| `demo_1_transcribe` | Transcribe this audio clip, make an SRT subtitle file, and write a short English summar... | `completed` | 6 | 117 s | 0.0117 | 4 pass, 0 warn, 0 fail | [result](demo_runs/demo_1_transcribe/result.md), [trace](demo_runs/demo_1_transcribe/trace.jsonl), [report](demo_runs/demo_1_transcribe/report.json) |
| `demo_2_tamil_tts` | Translate 'Welcome to Chennai! How can I help you today?' into Tamil and read it aloud ... | `completed` | 6 | 55 s | 0.0000 (cache used) | 9 pass, 0 warn, 0 fail | [result](demo_runs/demo_2_tamil_tts/result.md), [trace](demo_runs/demo_2_tamil_tts/trace.jsonl), [report](demo_runs/demo_2_tamil_tts/report.json) |
| `demo_3_budget_halt` | Transcribe this audio clip, make an SRT subtitle file, and write a short English summar... | `halted_budget_exceeded` | 2 | 5 s | 0.0000 (cache used) | 2 pass, 0 warn, 0 fail | [result](demo_runs/demo_3_budget_halt/result.md), [trace](demo_runs/demo_3_budget_halt/trace.jsonl), [report](demo_runs/demo_3_budget_halt/report.json) |
| `demo_4_ocr_hindi` | Read the text from this document image, summarize it in English, and generate Hindi aud... | `completed` | 10 | 188 s | 0.2905 | 8 pass, 0 warn, 0 fail | [result](demo_runs/demo_4_ocr_hindi/result.md), [trace](demo_runs/demo_4_ocr_hindi/trace.jsonl), [report](demo_runs/demo_4_ocr_hindi/report.json) |
| `demo_5_folder_lang` | Check all audio clips in this folder, transcribe them, and tell me which clip is Tamil ... | `completed` | 7 | 81 s | 0.0167 (cache used) | 3 pass, 0 warn, 0 fail | [result](demo_runs/demo_5_folder_lang/result.md), [trace](demo_runs/demo_5_folder_lang/trace.jsonl), [report](demo_runs/demo_5_folder_lang/report.json) |
| `demo_6_impossible` | Translate 'Welcome to Bodhan AI!' into French and save it. | `cannot_complete` | 1 | 4 s | 0.0000 | 0 pass, 0 warn, 0 fail | [result](demo_runs/demo_6_impossible/result.md), [trace](demo_runs/demo_6_impossible/trace.jsonl), [report](demo_runs/demo_6_impossible/report.json) |
<!-- DEMO_TABLE_END -->

Demo 5 uses `--max-steps 2` on purpose (budget too small) and demo 6 asks for an unsupported language (French). A cost of 0.0000 means every Bodhan call of that run was answered by the local cache (`.bodhan_cache/`, see "No waste" above); the Bodhan console is the authoritative bill.

**Not yet demonstrated.** I have not run a multi-page scanned PDF, a photographed worksheet with a table, or human-recorded Telugu clips. The pipelines for them (page-by-page OCR, Markdown tables from indic-ocr, language detection from transcripts) exist and are covered by unit tests with faked Bodhan calls, but they are untested on real files of those kinds.

Demo video (5 minutes or less): https://www.youtube.com/watch?v=jJ-awskNOzE

## Tests

```bash
pytest -q
```

Unit tests cover pricing, text splitting, script detection, audio chunking (long, short, missing file), multi-page PDF OCR, folder expansion, MP3/WAV output, verification checks, the output schema and structured errors of every tool (through the FastMCP client), LLM retries, the final-status rules and the Indian-language-text guard. End-to-end tests run the agent with a scripted LLM: one against the real `bodhan_mcp` stdio server with its free tools, others against faked paid tools (translate, speak, back-transcribe, cost pre-check, dedup, failed verification, missing and empty inputs). No API keys needed. Tests that need ffmpeg skip if it is absent.

## Trade-offs and known limitations

- `build_srt` takes `segments` as an argument, so a same-language subtitle file (for example Tamil subtitles for Tamil speech) still passes the transcript through the LLM. The guard covers the `text` and `content` arguments only.
- Audio is cut every 28 s without silence detection or overlap, so a word at a boundary can be split.
- Language identification of audio relies on the LLM reading transcripts; there is no dedicated detection tool.
- Verification thresholds (for example back-transcription similarity 0.60) are untuned heuristics.
- The cost pre-check ignores the cache, so it can stop a run that would have been free; it is conservative on purpose.
- A paid tool that fails after some chunks succeeded (for example chunk 3 of 5 of a long translation) reports only the error, so the cost of the earlier chunks is not added to the run budget; the Bodhan console is authoritative.
- `docker build` has not been tested yet.

## Pricing (INR)

| Model | Price |
|---|---|
| indic-transcribe | Rs 0.10 per input audio minute |
| indic-translate | Rs 0.20 per 10,000 output tokens |
| indic-speak | Rs 6 per 10,000 input characters |
| indic-ocr | Rs 0.20 per image |

Cache hits cost Rs 0 in this ledger; the Bodhan console is authoritative.

## AI assistance

Cursor AI (initial server, client and agent scaffolding), Groq and Gemini (prompting and debugging), Claude by Anthropic (code review and the second iteration: folder input, verification, cost pre-check, tests, documentation). I have read and can explain every line.