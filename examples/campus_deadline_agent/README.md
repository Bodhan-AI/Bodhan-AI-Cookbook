# Campus deadline agent

A student may receive an important campus notice as an image in a language
they do not read comfortably. This small agent routes it through Bodhan's
document OCR and translation tools, checks explicit dates against the
original evidence, and proposes calendar entries for student review.

**Bodhan models:** indic-ocr, indic-translate
**Format:** Python CLI with a self-contained HTML report; no extra LLM.
**Demo:** synthetic Telugu notice, translated into English for action detection.

The difference from a notice translator is the action boundary: the
agent identifies reviewable deadlines, abstains on ambiguous dates or
revisions, and exports a local calendar draft only after explicit selection.
It never connects to or writes to a calendar account.

## Setup

Python 3.10+ is sufficient. The recipe uses only the Python standard library.

    cd examples/campus_deadline_agent
    python -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt

For a live API run, obtain a key from https://console.bodhan.ai and set
Bodhan keys are model-specific. Create one Indic-OCR key and one Indic-Translate key.
Set BODHAN_OCR_API_KEY and BODHAN_TRANSLATE_API_KEY in your environment, or
use --prompt-keys to enter them privately in your interactive terminal.
BODHAN_API_KEY is an optional fallback for shared-key deployments. The
.env.example lists variables; the CLI does not automatically read .env files.
Never paste keys into chat, commit them, or include them in reports.
Check your available credits and the API's pricing before running.

## Run

### Offline demonstration (no key or network)

    python app.py analyse --fixture sample_data/notice_fixture.json --source-language te --language te

Open outputs/report.html in a browser. The synthetic fixture represents
five blocks from the included illustrated notice. Its translation and
confidence values are manually authored, **not actual Bodhan results**.
There should be two date candidates (project report, 2027-01-15; workshop
registration, 2027-01-22) and three manual-review blocks (publication date,
changed deadline, relative date). Select a reviewed candidate deliberately:

    python app.py export --report outputs/report.json --approve-index 1

The resulting outputs/deadline.ics is a local all-day draft for import,
not a scheduled reminder. Inspect the source notice before importing.

### Live Bodhan run

Once you have configured your own API key, try the synthetic PNG:

    python app.py analyse --image sample_data/notice_te.png --source-language te --language en --prompt-keys

Alternatively, use a PNG/JPEG smaller than 1 MB or a UTF-8 text file with
one block per line (--text notice.txt). Specify the actual source language.
Do not submit real private student data or documents unless authorized.

If OCR groups several statements into one box or reports low layout
confidence, the agent abstains. Review the source against the image;
then copy confirmed statements into a UTF-8 text file, one per line,
and run --text on that file. This explicit checkpoint avoids guessing
which date belongs to which action.

## How it works

1. **Observe**: call POST /v1/chat/completions using indic-ocr for
   images; skip OCR for text. Preserve layout bounding boxes when supplied,
   or fall back to the returned Markdown lines.
2. **Plan**: bounded rule-based agent scans each block for explicit
   year-month-day dates; skip translation calls on blocks without dates.
   Low layout confidence also sends the block to manual review.
3. **Call tools**: use the documented POST /v1/chat/completions translation transport for English interpretation if
   needed, then translate to the requested display language when different.
4. **Verify**: require exactly one valid ISO date in both source and
   translated block, an explicit deadline phrase, and no detected
   revision/negation. Reject a display translation that changes the date.
5. **Act only after approval**: show original evidence, English
   interpretation, display translation and trace; export accepts only
   a chosen candidate ID. It writes a local RFC 5545 calendar draft with a
   stable identifier, escaped text and UTF-8 line folding.

No embedded model instructions are executed. No source content enters
the tool trace (endpoint/status only), and no live API requests are retried
after a rate/budget error. Maximum 12 blocks and 1,500 characters per block;
at most one OCR call and two translation calls per dated block.

## Tests and verification

    python -m unittest -v
    # from cookbook root:
    python scripts/validate_recipe.py examples/campus_deadline_agent

Offline tests cover synthetic responses, OCR request construction,
translation request construction, date drift, negations, ambiguous and
relative dates, no-key behavior, guarded calendar export and HTML escaping.
### Live verification on the synthetic Telugu notice (28 December 2026)

- Indic-OCR returned HTTP 200. All five notice statements matched the
  manually authored ground truth exactly, but the OCR grouped the five
  lines in a single low-layout-confidence block. The agent correctly
  abstained rather than assigning dates to actions automatically.
- The reviewer compared those lines with the synthetic original and
  passed the confirmed text, one statement per line, to the agent.
- Indic-Translate's documented chat-completions transport returned
  HTTP 200 for all four dated statements. We accepted two candidates
  (2027-01-15 and 2027-01-22) and sent three statements to review:
  publication date (reformatted by translation), revised deadline
  (multiple dates), and a relative date. A reviewed all-day ICS draft
  exported successfully. This is one synthetic example, not a benchmark.
- The direct /translate transport returned HTTP 404 during this run;
  the recipe now uses the documented equivalent chat-completions
  transport. No credentials are included.

## Limitations

- Dates must be explicit ISO dates (native digits supported). Numeric
  slash dates, natural-language dates and cross-block context go to review.
- This is a conservative heuristic, not a factuality guarantee. Semantic
  translation errors, misread OCR and deadlines with unusual phrasing may
  be missed. OCR confidence describes layout, not text accuracy. Review
  the original image and confirm the deadline yourself.
- Only a single notice page is supported; split multi-page documents.
- No reminders, accounts or external calendar actions are created.
- Generated reports contain document text. Keep outputs private by default.

## AI assistance

ChatGPT helped design, implement and test this initial prototype. Before
contributing, the applicant should run the live example, inspect the
actual outputs, review the code, record any changes and disclose assistance
in the PR template.
