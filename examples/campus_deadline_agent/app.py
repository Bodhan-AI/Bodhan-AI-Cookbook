"""Extract reviewable student deadline candidates from Indic notices."""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import getpass
import html
import json
import os
import re
import unicodedata
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

BASE = "https://api.bodhan.ai"
MAX_BLOCKS = 12
MAX_CHARS = 1500
LANGUAGES = {"en", "hi", "te", "ta", "kn", "ml", "bn", "mr", "gu", "or",
             "as", "pa", "ur", "ne", "sa"}
DATE = re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)")
ACTION = re.compile(r"\b(deadline|due|last date|submit\b.{0,120}\bby|register\b.{0,120}\bby|apply\b.{0,120}\bby|registration closes|applications close)\b", re.I)
UNSAFE = re.compile(r"\b(not|no longer|cancel\w*|postpon\w*|extend\w*|revis\w*|except|tentative|changed|withdraw\w*)\b", re.I)


@dataclass(frozen=True)
class Block:
    source: str
    bbox: list[int] | None = None
    confidence: float | None = None


@dataclass(frozen=True)
class Candidate:
    id: int
    date: str
    source: str
    english: str
    display: str
    bbox: list[int] | None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Bodhan:
    """Bounded tool client. No retries or third-party LLM required."""

    def __init__(self, key: str = "", *, ocr_key: str = "", translate_key: str = ""):
        self.ocr_key = ocr_key.strip() or key.strip()
        self.translate_key = translate_key.strip() or key.strip()
        if not (self.ocr_key or self.translate_key):
            raise ValueError("Configure model-specific Bodhan keys before live mode.")
        self.trace: list[dict] = []

    def _post(self, endpoint: str, body: dict) -> dict:
        key = self.ocr_key if body.get("model") == "indic-ocr" else self.translate_key
        if not key:
            raise ValueError(f"Missing API key for {endpoint}")
        req = urllib.request.Request(
            BASE + endpoint, data=json.dumps(body, ensure_ascii=False).encode(),
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.build_opener(NoRedirect()).open(req, timeout=120) as response:
                result = json.load(response)
                status = response.status
        except urllib.error.HTTPError as exc:
            # Do not log response bodies, which could contain private content.
            self.trace.append({"tool": endpoint, "model": body.get("model"), "status": exc.code})
            if exc.code == 429:
                raise RuntimeError("Bodhan rate or budget limit: stop and retry later.") from None
            raise RuntimeError(f"Bodhan request failed (HTTP {exc.code}).") from None
        except (urllib.error.URLError, TimeoutError, ValueError):
            raise RuntimeError("Bodhan request failed or returned invalid JSON.") from None
        self.trace.append({"tool": endpoint, "model": body.get("model"), "status": status})
        if not isinstance(result, dict):
            raise RuntimeError("Unexpected Bodhan response.")
        return result

    def ocr(self, path: Path) -> list[Block]:
        if path.stat().st_size > 1_000_000:
            raise ValueError("Use a PNG/JPEG under 1 MB.")
        data = path.read_bytes()
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif data.startswith(b"\xff\xd8\xff"):
            mime = "image/jpeg"
        else:
            raise ValueError("Input must be a PNG or JPEG image.")
        result = self._post("/v1/chat/completions", {
            "model": "indic-ocr",
            "messages": [{"role": "user", "content": [{"type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}}]}],
            "table_format": "markdown",
        })
        blocks = []
        for item in sorted(result.get("blocks", []), key=lambda b: b.get("order", 0)):
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                blocks.append(Block(text.strip(), item.get("bbox_xyxy"), item.get("conf")))
        if blocks:
            return blocks
        # Explicit fallback: no layout/score claims when only Markdown is present.
        text = result["choices"][0]["message"]["content"]
        return [Block(line.strip()) for line in text.splitlines() if line.strip()]

    def translate(self, text: str, target: str) -> str:
        if target not in LANGUAGES:
            raise ValueError("Unsupported target language")
        result = self._post("/v1/chat/completions", {
            "model": "indic-translate",
            "messages": [{"role": "user", "content": text}],
            "target_language_code": target,
        })
        output = result.get("choices", [{}])[0].get("message", {}).get("content")
        if not isinstance(output, str) or not output.strip():
            raise RuntimeError("Translation missing from response.")
        return output.strip()


class Fixture:
    """Synthetic, explicit mock translations; never described as model results."""

    def __init__(self, path: Path):
        self.rows = json.loads(path.read_text(encoding="utf-8"))
        self.trace: list[dict] = []

    def ocr(self, path: Path) -> list[Block]:
        self.trace.append({"tool": "fixture_ocr", "status": "synthetic"})
        return [Block(row["source"], row.get("bbox"), row.get("confidence")) for row in self.rows]

    def translate(self, text: str, target: str) -> str:
        self.trace.append({"tool": "fixture_translate", "target": target, "status": "synthetic"})
        return next(row[target] for row in self.rows if row["source"] == text)


def iso_dates(text: str) -> set[str]:
    # Normalize native digits, but never guess regional slash-date formats.
    normalized = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)
    found = set()
    for year, month, day in DATE.findall(normalized):
        try:
            found.add(dt.date(int(year), int(month), int(day)).isoformat())
        except ValueError:
            continue
    return found


def analyse(blocks: list[Block], client, language: str, *, source_language: str) -> dict:
    """A bounded, rule-based agent: select tools, verify evidence, or abstain."""
    if len(blocks) > MAX_BLOCKS:
        raise ValueError(f"Use at most {MAX_BLOCKS} blocks per notice; split the page first.")
    candidates: list[Candidate] = []
    review = []
    for i, block in enumerate(blocks, 1):
        if len(block.source) > MAX_CHARS:
            raise ValueError(f"Block {i} is too long; split it first.")
        original_dates = iso_dates(block.source)
        # Do not spend translation calls on blocks with no explicit supported date.
        if not original_dates:
            review.append({"block": i, "source": block.source, "reason": "No explicit ISO date; manual review."})
            continue
        if block.confidence is not None and block.confidence < 0.75:
            review.append({"block": i, "source": block.source, "reason": "Low OCR layout confidence; verify image."})
            continue
        english = block.source if source_language == "en" else client.translate(block.source, "en")
        reason = None
        if len(original_dates) != 1 or iso_dates(english) != original_dates:
            reason = "Multiple dates or translation changed the date."
        elif not ACTION.search(english):
            reason = "No explicit action/deadline phrase."
        elif UNSAFE.search(english):
            reason = "Possible exception, cancellation, negation or revised date."
        if reason:
            review.append({"block": i, "source": block.source, "english": english, "reason": reason})
            continue
        display = english if language == "en" else (block.source if language == source_language else client.translate(block.source, language))
        if iso_dates(display) != original_dates:
            review.append({"block": i, "source": block.source, "english": english,
                           "reason": "Target translation changed the date."})
            continue
        candidates.append(Candidate(i, next(iter(original_dates)), block.source, english, display, block.bbox))
    return {"candidates": [asdict(c) for c in candidates], "review": review, "trace": client.trace}


def ics_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")


def fold_ical(line: str) -> str:
    # RFC 5545: fold at 75 octets without splitting a UTF-8 codepoint.
    parts, current = [], ""
    for char in line:
        if len((current + char).encode("utf-8")) > 75:
            parts.append(current)
            current = " " + char
        else:
            current += char
    return "\r\n".join(parts + [current])


def export_calendar(report: dict, selected: int, path: Path) -> None:
    item = next((c for c in report["candidates"] if c["id"] == selected), None)
    if item is None:
        raise ValueError("Only an explicitly reviewed candidate may be exported.")
    date = dt.date.fromisoformat(item["date"])
    uid = hashlib.sha256((item["source"] + str(date)).encode()).hexdigest()[:24]
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Campus Deadline Agent//EN", "BEGIN:VEVENT",
             f"UID:{uid}@campus-deadline.local", f"DTSTAMP:{timestamp}",
             f"DTSTART;VALUE=DATE:{date:%Y%m%d}",
             f"DTEND;VALUE=DATE:{date + dt.timedelta(days=1):%Y%m%d}",
             "SUMMARY:" + ics_escape("Review campus deadline: " + item["display"]),
             "DESCRIPTION:" + ics_escape("Unverified notice; review original: " + item["source"]),
             "END:VEVENT", "END:VCALENDAR"]
    path.write_bytes(("\r\n".join(fold_ical(line) for line in lines) + "\r\n").encode())


def report_html(report: dict) -> str:
    esc = html.escape
    cards = []
    for row in report["candidates"]:
        cards.append(f"""<article><span class="badge">REVIEW #{row['id']}</span>
<h2>{esc(row['date'])}</h2><p class="action">{esc(row['display'])}</p>
<details open><summary>Original evidence</summary><p>{esc(row['source'])}</p>
<p class="note">English interpretation: {esc(row['english'])}</p></details></article>""")
    review = "".join(f"<li><b>{esc(r['reason'])}</b><p>{esc(r['source'])}</p></li>" for r in report["review"])
    trace = "".join(f"<li>{esc(str(x['tool']))} {esc(str(x.get('model', '')))}: {esc(str(x['status']))}</li>" for x in report["trace"])
    mode = "Synthetic fixture — no API calls" if report["mode"] == "fixture" else "Bodhan API results — verify against original"
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Campus Deadline Agent</title><style>
*{{box-sizing:border-box}}body{{font:16px system-ui,sans-serif;background:#eef2f6;color:#14263c;margin:0}}
main{{max-width:920px;margin:auto;padding:28px}}header{{background:#123f50;color:white;padding:32px;border-radius:22px}}
h1{{font-size:clamp(24px,5vw,44px);margin:8px 0}}h2{{margin:10px 0}}.badge{{font-size:12px;font-weight:800;letter-spacing:1px;color:#14706a}}
article,section{{background:white;padding:22px;margin-top:18px;border-radius:16px;border:1px solid #dae2e9}}
.action{{font-size:20px;line-height:1.6}}.note,small{{color:#526373}}summary{{cursor:pointer;font-weight:650}}li{{margin:14px 0}}
.warn{{padding:16px;background:#fff4d5;border-radius:12px;color:#58441a}}p{{overflow-wrap:anywhere}}
</style><main><header><small style="color:#cce6e9">BODHAN COOKBOOK RECIPE · CAMPUS ACCESSIBILITY</small>
<h1>Campus Deadline Agent</h1><p>Read a notice. Check the date. Choose what to save.</p><strong>{mode}</strong></header>
<p class="warn">These are suggestions, not verified deadlines. No calendar event is created automatically; inspect the original notice before exporting.</p>
{''.join(cards) or '<article>No actionable dates found.</article>'}
<section><h2>Needs manual review</h2><ul>{review or '<li>None</li>'}</ul></section>
<section><h2>Tool trace</h2><ol>{trace or '<li>No tools invoked.</li>'}</ol></section></main></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("analyse")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--image", type=Path)
    source.add_argument("--text", type=Path)
    source.add_argument("--fixture", type=Path)
    run.add_argument("--source-language", choices=sorted(LANGUAGES), default="te")
    run.add_argument("--language", choices=sorted(LANGUAGES), default="te")
    run.add_argument("--prompt-keys", action="store_true", help="Read missing API keys without echoing them.")
    run.add_argument("--output", type=Path, default=Path("outputs/report.json"))
    export = sub.add_parser("export")
    export.add_argument("--report", type=Path, required=True)
    export.add_argument("--approve-index", type=int, required=True)
    export.add_argument("--output", type=Path, default=Path("outputs/deadline.ics"))
    args = parser.parse_args()
    if args.command == "export":
        report = json.loads(args.report.read_text(encoding="utf-8"))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        export_calendar(report, args.approve_index, args.output)
        print(f"Saved reviewed calendar draft: {args.output}")
        return
    if args.fixture:
        client = Fixture(args.fixture)
        blocks = client.ocr(args.fixture)
    else:
        shared = os.environ.get("BODHAN_API_KEY", "")
        ocr_key = os.environ.get("BODHAN_OCR_API_KEY", "")
        translate_key = os.environ.get("BODHAN_TRANSLATE_API_KEY", "")
        if args.prompt_keys:
            if args.image and not (ocr_key or shared):
                ocr_key = getpass.getpass("Indic-OCR API key: ")
            if (args.source_language != "en" or args.language != "en") and not (translate_key or shared):
                translate_key = getpass.getpass("Indic-Translate API key: ")
        client = Bodhan(shared, ocr_key=ocr_key, translate_key=translate_key)
        blocks = client.ocr(args.image) if args.image else [
            Block(line.strip()) for line in args.text.read_text(encoding="utf-8").splitlines() if line.strip()]
    report = analyse(blocks, client, args.language, source_language=args.source_language)
    report["mode"] = "fixture" if args.fixture else "live"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    args.output.with_suffix(".html").write_text(report_html(report), encoding="utf-8")
    print(f"{len(report['candidates'])} reviewable candidates; {len(report['review'])} manual-review blocks.")
    print(f"Saved {args.output} and {args.output.with_suffix('.html')}")


if __name__ == "__main__":
    main()
