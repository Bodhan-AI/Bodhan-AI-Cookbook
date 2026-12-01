# Design

## Architecture

```mermaid
flowchart LR
    user(["Task + files"]) --> cli["bodhan_agent CLI"]
    subgraph agent["bodhan_agent"]
        cli --> loop["Orchestrator loop"]
        loop <-->|"metadata only"| planner[["Planner LLM"]]
        loop --> guards{"Guards: Indic text, plan, budget"}
        loop --> local["Local tools: submit_plan, compose_text,<br/>classify_texts, write_text, assemble_document, finish"]
        local <-->|"English in, English out"| writer[["Quarantined LLM, no tools"]]
        loop --> out["result.md, report.json, trace.jsonl, artifacts/"]
    end
    guards -->|"MCP over stdio"| tools
    subgraph server["bodhan_mcp"]
        tools["10 MCP tools"] --> core["Limits, verification,<br/>cache, cost meter"]
        core --> client["Bodhan client: retries,<br/>adaptive concurrency"]
    end
    client --> api[("Bodhan API:<br/>Transcribe, Translate, Speak, OCR")]
```

Two programs with one contract between them, MCP:

- **`bodhan_mcp`** is useful on its own to any MCP client. All model-specific knowledge lives here: limits,
  chunking, verification, retries, prices. Media moves by file path, and every tool writes its outputs to files
  and returns paths plus metadata, so results chain without passing megabytes through a context window.
- **`bodhan_agent`** is an MCP client like any other. It holds no model knowledge beyond the shared language
  registry. It adds planning, budgets across calls, the guards, the verification gate and the reports.

## The agent loop

```mermaid
flowchart TD
    start(["start"]) --> prep["Inspect inputs and list capabilities: free, no LLM"]
    prep --> turn["Planner LLM turn"]
    turn --> any{"Tool calls?"}
    any -->|"no: nudge, at most twice"| turn
    any -->|"yes: run independent calls in parallel"| guard{"Indian-language text the user did not type?"}
    guard -->|"yes"| e1["INDIC_TEXT_NOT_ALLOWED"]
    guard -->|"no"| planned{"Paid tool before an accepted plan?"}
    planned -->|"yes"| e2["PLAN_REQUIRED"]
    planned -->|"no"| money{"Budget left?"}
    money -->|"no"| e3["BUDGET_EXHAUSTED"]
    money -->|"yes"| mcpcall["MCP call, max_cost_inr = its share of the remaining budget"]
    mcpcall --> record["Record cost, outputs, verification"]
    record --> view["Firewall: metadata back to the planner"]
    e1 --> turn
    e2 --> turn
    e3 --> turn
    view --> turn
    any -->|"finish"| gate{"Verification gate"}
    gate -->|"refused, with reasons, at most 3 times"| turn
    gate -->|"accepted"| write["Copy verified deliverables; write result.md and report.json"]
    turn -->|"step or time limit, LLM failure"| stop["Auto-finish as failed; nothing is claimed"]
    stop --> write
```

1. **Prepare (free).** `inspect_media` on every input and `list_capabilities`; the planner starts with a summary of
   the inputs (kinds, durations, pages, text formats, cost estimates, content flags) but not their contents.
2. **Plan.** The planner must call `submit_plan` with every deliverable (kind, language, format, target
   duration), the intended steps and its assumptions. Code checks feasibility before any money moves: each
   deliverable's language against the model that must produce it, and a lower-bound cost against the budget
   (OCR pages, audio minutes, speech characters, at the hosted prices). "Dub this video into French" and "budget
   too small" end here at ₹0. Paid tools are refused until a plan is accepted.
3. **Act.** Calls in one turn run concurrently; each paid call gets `max_cost_inr` equal to its share of what is
   left, so parallel calls cannot overspend together. Every call carries a one-sentence `why`, recorded in the
   trace.
4. **Finish.** `finish` passes through a verification gate. Each listed file must come from a tool in this run,
   must not have failed verification, must be the right kind for its deliverable, and Indian-language
   deliverables must come from a Bodhan model. A deliverable the plan makes from input files cannot be text the
   planner wrote itself (`write_text`, or `assemble_document` with no file section): the planner never sees their
   content, so that text could only be invented. A live run did exactly that on 2 December, "giving the English
   text" of two Telugu clips with sentences of its own; a regression test now replays it. A success must cover every planned deliverable. Audio more than 25 % off its requested
   length is sent back once to be redone, and is reported as an issue if delivered anyway. Refusals go back to
   the planner with reasons. Only gated files are
   copied to `artifacts/`.
5. **Report.** `result.md` and `report.json` are written by code from the run state, not by the LLM. The LLM
   contributes only short fields (the summary, assumptions and issues), and they pass the same
   Indian-language-text guard as every other planner argument.

If the planner stops early, loops, hits the step or time limit, or the LLM endpoint fails, the agent finishes on
its own with status `failed`. It lists any verified intermediate files and claims nothing.

## Tool design

Written for a third-party client that sees only names, descriptions and schemas:

- **Whole files in, files out.** No tool asks the caller to chunk. Paths are validated, sandboxed when
  `BODHAN_MCP_ALLOWED_DIRS` is set, and a wrong path gets "did you mean" suggestions.
- **Results share one shape:** output paths, `verification` (`pass` / `warn` / `fail` with named checks),
  `usage` per model and `cost_inr`, plus `warnings` and `content_flags` where they apply. Short text is inlined; long text stays in the
  file.
- **Structured errors, never crashes:** `{"error": {"code", "message", "hint", "retryable", "details"}}` with 20
  codes. Hints say what to do next ("Indic-Speak reads text; it does not translate. Translate it first with
  translate_text(target_language='bn')"). Unknown tools and arguments get the closest valid name. Validation
  errors name fields without echoing values. A call that fails part-way still reports what it spent.
- **Descriptions state limits, prices and chaining**, e.g. `transcribe_audio(timestamps=true)` → `translate_text`
  → `build_subtitles`. A `bodhan://guide` resource covers flows and error codes.

### Model limits handled inside the tools

| Model | Limit | Handling |
| --- | --- | --- |
| Indic-Transcribe | 30 s per request | Decode with ffmpeg; detect pauses (threshold adapted to the file's loudness); cut windows ≤ 25 s at pauses, or ≤ 14 s for subtitle timing; trim silence and skip silent windows, which are not billed; transcribe in parallel. A window that loops is re-split into halves (new inputs), falling back to collapsing the repeats. |
| Indic-Translate | Context and output length | Translate by structure: paragraphs, Markdown blocks and table cells, subtitle cues, segments. Long units are split at sentences; truncated or empty answers are halved and retried. A wrong-script answer is retried once sentence by sentence. Units with no letters (numbers, code) or already in the target language are kept as they are. |
| Indic-Speak | Short inputs | Sentence-aligned chunks of about 250 characters, joined with pauses (longer between paragraphs). Markdown is converted to speakable text. The text's script must match the language, which catches untranslated input before money is spent. |
| Indic-OCR | One image per request | PDFs rasterised page by page, multi-frame TIFFs frame by frame, photos EXIF-rotated and resized for legibility. A PDF's embedded text layer is ignored: every page is read by Indic-OCR. |

### Verification

| Tool | Checks |
| --- | --- |
| `transcribe_audio` | All windows transcribed, no repetition loops, speech found, language identified |
| `translate_text` | Every unit translated, nothing truncated, target script, nothing left untranslated, numbers preserved, plausible length, structure preserved (table shapes, cue counts) |
| `synthesize_speech` | Every chunk **back-transcribed** with Indic-Transcribe and graded (character error rate, length ratio). Failing chunks are re-synthesised in smaller pieces; the repair is kept only if it is better. Also checks for silent audio and implausible durations. |
| `ocr_document` | All pages read, text found, no repetition loops |
| `build_subtitles` | Cue validity (order, overlaps, line lengths), every word kept |

A later re-check (`verify_speech`, `verify_translation`) can lower an output's status, never raise it.

## No waste, budgets, reliability

- **The same input is never sent to the same model twice.** Every request goes through a content-addressed cache
  keyed by a sha256 of the base URL, model, parameters and payload, held in memory and on disk. Identical
  requests in flight share one future (single-flight). Repairs always send *different* inputs (halves of a window
  or chunk), and identical pages, clips or sentences are sent once. The tests count request-body hashes at the
  fake API and assert zero duplicates.
- **Budget, in three layers.** (1) The plan's lower-bound estimate refuses impossible budgets at ₹0. (2) The agent
  caps each call at its share of the remaining budget. (3) The server's meter refuses a call whose own estimate
  exceeds its cap before sending anything, and reserves each request's cost while it is in flight, so concurrent
  requests cannot overshoot. Cache hits are free and reported as hits.
- **Reliability.** Jittered exponential backoff on 429/5xx/timeouts that honours `Retry-After`; an adaptive
  per-model concurrency limit (it halves on 429 and recovers slowly, and never exceeds the parallel limit the
  gateway advertises, under LiteLLM's header name too); per-call and per-run timeouts. A 429's `Retry-After` holds
  back every request for that model, not only the refused one: the live gateway refuses them all until then, and
  before this change one worksheet met 20 refusals where it now meets one. If `POST /translate` answers 404, the
  client switches to the chat-completions route for indic-translate for the rest of the run; one request probes the
  route while the others wait, instead of every unit trying it. The LLM client adapts the same way: if the endpoint refuses `temperature` or `max_tokens` (OpenAI's
  reasoning models refuse both), it leaves `temperature` out or sends `max_completion_tokens` (at least 1,024, since
  hidden reasoning counts against it) for the rest of the run. Any other rejection fails at once. Like the Bodhan
  client, the LLM client waits out a 429 for as long as the endpoint asks (`Retry-After`, or Gemini's `RetryInfo`)
  if that is 60 s or less. A longer wait (a spent daily quota) or an account with no credit (`insufficient_quota`)
  fails at once with the endpoint's own reason, since no retry within the run could help. Gemini 3's thought
  signatures on tool calls go back with the next turn, which it requires.

## Where the LLM is used, and why

| Use | What it sees | What it may produce |
| --- | --- | --- |
| Planner (tool calling) | The task, input metadata, tool results with content withheld | Tool calls, English summaries and notes from metadata, never what a file says (a quoted passage it was not shown is refused); Indian-script words only if the user typed them |
| Writer (`compose_text`) | English source files, as data | English text written to a file; its output is rejected if it contains any Indian script |
| Classifier (`classify_texts`) | One English text, as data | One label from the planner's list |

The LLM plans, and writes English where a task needs new text, such as a summary or an answer. It never
transcribes, reads images, speaks, translates, or writes or edits Indian-language text. Indian-language text in
the agent's world comes only from translate_text, transcribe_audio and ocr_document.

**Prompt injection** is handled structurally, not by asking the model to behave. This is the dual-LLM pattern (a
privileged planner and a quarantined reader), with provenance checks at the gate in the spirit of CaMeL.

- The planner, which chooses tools, never receives text from inputs. The firewall withholds content fields,
  Indian-script text and instruction-like strings, and truncates long strings. Upstream error messages are
  stripped of any input the API echoes back.
- The writer, which reads content, has no tools, and its output goes only into files.

So an instruction hidden in a PDF can at worst colour a summary; it cannot trigger a tool call or a leak.
Injection heuristics (`content_flags`) only label suspicious inputs for the report. The test suite asserts that an
injected instruction never appears in any request to the planner.

## Observability

- `trace.jsonl`: one `step` line per tool call with its reason, the arguments sent (after the agent's budget and
  output overrides), a result summary, latency, cost and the running total. Around those lines: every LLM turn,
  every full tool result, guard and gate decisions, and the files the agent wrote.
- `python -m bodhan_agent.replay out/trace.jsonl` re-sends every recorded tool call without the LLM. With the
  run's cache it costs nothing and reports whether each verification status matches.
- `report.json` holds per-call timing, reason and cost, and a `quality_targets` section: verification, no waste,
  budget, latency and honest failure, each met or missed with the reason (for latency, the slowest calls and the
  LLM's share of the time).
- `llm_calls/` holds each LLM request and response, and `server.log` the tool server's log.

## Trade-offs and alternatives

- **Dual LLM vs. one LLM that reads everything.** One LLM is simpler and could summarise Indian-language text
  directly, but that is the LLM translating, it would let injected text steer tool calls, and it breaks the "LLM
  never writes Indian-language text" rule as soon as it quotes its input. The cost: one extra Indic-Translate
  call (to English) before summarising, a few paise.
- **LLM planning vs. fixed pipelines.** Fixed pipelines per task type would be predictable, but they need task
  classification, which is special-casing by another name, and they fail on novel wording. Instead the planner is
  free, and code gates (plan, budget, Indic text, verification) bound what it can do wrong.
- **Language identification by script.** Bodhan's transcription API returns no language, and a third-party
  language-ID model would be another speech model. The transcript's writing system identifies most languages
  outright; same-script languages are told apart by common words, and the result reports its confidence and
  alternatives.
- **Back-transcription for TTS checks.** It adds ₹0.10 per minute of generated speech and some latency, which is
  small next to the speech cost (₹6 per 10,000 characters), and it catches dropped sentences, wrong languages and
  loops. It can be turned off per call (`verify=false`).
- **Caching per run directory by default.** Reported costs are honest cold costs. `--cache-dir` shares the cache
  across runs to make reruns free.

## Known limitations

See the README's [Limitations](README.md#limitations). In addition:

- The planner's quality bounds the agent's: a weak tool-calling model may need more steps. The gates keep its
  mistakes from becoming false claims or overspending.
- Content flags are English and Hindi heuristics. They label inputs for the report and are not the defence
  against injection.
