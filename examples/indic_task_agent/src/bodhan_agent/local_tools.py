"""Tools that run inside the agent: planning, English writing (quarantined LLM), assembly, and the finish gate."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from bodhan_mcp.core import subtitles
from bodhan_mcp.core.injection import scan
from bodhan_mcp.core.langid import INDIAN_SCRIPTS, contains_indian_script, script_counts
from bodhan_mcp.core.paths import PathPolicy, decode_text
from bodhan_mcp.core.textseg import word_count

from . import planning, prompts
from .config import AgentConfig
from .llm import LLM
from .state import RANK, Artifact, Deliverable, RunState
from .toolbox import function_schema
from .trace import Trace

TEXT_LIMIT = 120_000  # characters of source text compose_text and classify_texts will read
AUDIO_TOLERANCE = 0.25

_STR = {"type": "string"}
SCHEMAS = [
    function_schema("submit_plan", planning.DESCRIPTION, planning.PARAMETERS),
    function_schema(
        "compose_text",
        "Write English text (a summary, an answer, a script) from English source files, with a separate LLM that "
        "never sees your tools. Sources must be English: translate others with translate_text first. Output is "
        "written to a file; you receive its path and word count, not the text.",
        {
            "type": "object",
            "properties": {
                "instruction": {"type": "string", "description": "What to write, in English."},
                "source_paths": {"type": "array", "items": _STR, "description": "English text files to use."},
                "target_words": {"type": "integer", "description": "About how many words (140 per spoken minute)."},
                "output_name": {"type": "string", "description": "ASCII file-name stem."},
            },
            "required": ["instruction", "source_paths", "output_name"],
        },
    ),
    function_schema(
        "classify_texts",
        "Answer one closed question about each English text file by choosing one of your labels (e.g. is it "
        "about rain: yes/no). You receive only the labels.",
        {
            "type": "object",
            "properties": {
                "question": _STR,
                "labels": {"type": "array", "items": _STR, "description": "2 to 10 short English labels."},
                "paths": {"type": "array", "items": _STR},
            },
            "required": ["question", "labels", "paths"],
        },
    ),
    function_schema(
        "write_text",
        "Write a short English note yourself, from the task and tool metadata only (e.g. which files are in which "
        "language). You never see file contents, so never write what a file says: no transcripts, translations, "
        "summaries or quotes (quoted passages that are not in the task are refused). A deliverable the plan makes "
        "from input files cannot be made of your text alone.",
        {
            "type": "object",
            "properties": {"content": _STR, "output_name": _STR, "format": {"type": "string", "enum": ["txt", "md"]}},
            "required": ["content", "output_name"],
        },
    ),
    function_schema(
        "assemble_document",
        "Build one Markdown file from sections. Each section has an English heading plus either the path of a "
        "file produced in this run or an input file (copied in verbatim by code), or short English text of yours "
        "that states no file content. This is how file content (e.g. each file's translation under its name) "
        "reaches a deliverable.",
        {
            "type": "object",
            "properties": {
                "title": _STR,
                "output_name": _STR,
                "sections": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"heading": _STR, "path": _STR, "text": _STR},
                        "required": ["heading"],
                    },
                },
            },
            "required": ["title", "output_name", "sections"],
        },
    ),
    function_schema(
        "finish",
        "End the run. Code checks every listed file: it must come from a tool in this run and must not have failed "
        "verification; with status 'success' every planned deliverable must be covered. You get a refusal with "
        "reasons otherwise.",
        {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["success", "partial", "failed"]},
                "summary": {"type": "string", "description": "Short, factual English for the user."},
                "deliverables": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": _STR,
                            "deliverable_id": {"type": "string", "description": "The plan's id for this file."},
                            "description": _STR,
                        },
                        "required": ["path"],
                    },
                },
                "assumptions": {"type": "array", "items": _STR},
                "issues": {"type": "array", "items": _STR},
            },
            "required": ["status", "summary"],
        },
    ),
]
NAMES = {s["function"]["name"] for s in SCHEMAS}


def _err(code: str, message: str, hint: str | None = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "hint": hint, "retryable": False}}


QUOTE = re.compile(r"\"([^\"\n]+)\"|“([^”\n]+)”")
FILE_CONTENT_HINT = (
    "Put a file's own text in the deliverable with assemble_document (a section with its path is copied in "
    "verbatim), or write English from English sources with compose_text."
)


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def unseen_quotes(text: str, seen: str) -> list[str]:
    """Quoted passages of four or more words that are not in `seen` (what the planner was shown, i.e. the task).

    The planner never sees file contents, so a quotation it writes is either the user's own words or invented.
    """
    known = f" {' '.join(_words(seen))} "
    quotes = []
    for m in QUOTE.finditer(text):
        quoted = m.group(1) or m.group(2)
        words = _words(quoted)
        if len(words) >= 4 and f" {' '.join(words)} " not in known:
            quotes.append(quoted.strip())
    return quotes


def _unseen(quotes: list[str]) -> dict[str, Any]:
    shown = "; ".join(f'"{q[:80]}"' for q in quotes)
    return _err(
        "UNSEEN_TEXT",
        f"You quote text you were never shown ({shown}). You do not see file contents, so it would be invented.",
        FILE_CONTENT_HINT,
    )


def indic_share(text: str) -> float:
    counts = script_counts(text)
    letters = sum(counts.values())
    return sum(n for s, n in counts.items() if s in INDIAN_SCRIPTS) / letters if letters else 0.0


def readable_text(path: Path) -> str:
    """Plain text of a text, Markdown, subtitle or segments file."""
    raw = decode_text(path.read_bytes(), path.name)
    if path.name.endswith(".json"):
        try:
            data = json.loads(raw)
            return "\n".join(str(s.get("text", "")) for s in data.get("segments", []))
        except (ValueError, AttributeError):
            return raw
    if subtitles.looks_like_subtitles(raw):
        return "\n".join(c.text for c in subtitles.parse_subtitles(raw))
    return raw


class LocalTools:
    def __init__(self, config: AgentConfig, state: RunState, llm: LLM, trace: Trace, caps: Any) -> None:
        self.config, self.state, self.llm, self.trace, self.caps = config, state, llm, trace, caps
        roots = [p if p.is_dir() else p.parent for p in config.files] + [config.out]
        self.roots = [r.resolve() for r in roots]

    async def dispatch(self, name: str, args: dict[str, Any], step: int) -> dict[str, Any]:
        handler = getattr(self, f"_{name}")
        return await handler(args, step)

    # -- helpers ---------------------------------------------------------------

    def _resolve(self, raw: Any) -> Path | dict[str, Any]:
        path = Path(str(raw or "")).expanduser()
        path = (path if path.is_absolute() else Path.cwd() / path).resolve()
        if not any(path == r or path.is_relative_to(r) for r in self.roots):
            return _err("PATH_NOT_ALLOWED", f"{raw} is outside the input and output directories.")
        if not path.is_file():
            return _err("FILE_NOT_FOUND", f"{raw} does not exist.", "Use a path returned by a tool in this run.")
        return path

    def _english_sources(self, paths: list[Any]) -> list[tuple[str, str]] | dict[str, Any]:
        sources, total = [], 0
        for raw in paths:
            path = self._resolve(raw)
            if isinstance(path, dict):
                return path
            try:
                text = readable_text(path)
            except Exception:
                return _err("UNSUPPORTED_FORMAT", f"{path.name} is not a text file.")
            if indic_share(text) > 0.05:
                return _err(
                    "SOURCE_NOT_ENGLISH",
                    f"{path.name} is not in English; the LLM only reads English.",
                    f"Translate it first: translate_text(target_language='en', text_path='{path}').",
                )
            total += len(text)
            if total > TEXT_LIMIT:
                return _err("INPUT_TOO_LARGE", f"The sources exceed {TEXT_LIMIT} characters.", "Use fewer sources.")
            self.state.flag(str(path), scan(text))
            sources.append((path.name, text))
        return sources

    def _write(self, stem: str, suffix: str, content: str) -> Path:
        self.config.work_dir.mkdir(parents=True, exist_ok=True)
        path = PathPolicy.output_file(self.config.work_dir, stem or "output", suffix)
        path.write_text(content, encoding="utf-8")
        self.trace.event("local_file", path=str(path), text=content)  # lets a replay restore agent-written files
        return path

    # -- tools -----------------------------------------------------------------

    async def _submit_plan(self, args: dict[str, Any], step: int) -> dict[str, Any]:
        result = planning.submit_plan(self.state, self.caps, args)
        self.trace.event("plan", step=step, result=result)
        return result

    async def _compose_text(self, args: dict[str, Any], step: int) -> dict[str, Any]:
        sources = self._english_sources(args.get("source_paths") or [])
        if isinstance(sources, dict):
            return sources
        target = args.get("target_words")
        target = int(target) if isinstance(target, int | float) and target > 0 else None
        body = "\n\n".join(f'<source name="{name}">\n{text}\n</source>' for name, text in sources)
        user = f"INSTRUCTION: {args.get('instruction', '')}\n"
        if target:
            user += f"LENGTH: about {target} words.\n"
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": prompts.WRITER},
            {"role": "user", "content": f"{user}\nSOURCES:\n{body or '(none)'}"},
        ]
        text, problems = "", ["no attempt"]
        for _ in range(3):
            reply = await self.llm.chat(messages, purpose="compose", temperature=0.3)
            text = (reply.content or "").strip()
            words = word_count(text)
            problems = []
            if not text:
                problems.append("The text is empty.")
            if contains_indian_script(text):
                problems.append("Use English in Latin script only; write names in Latin letters.")
            if target and not (1 - AUDIO_TOLERANCE) * target <= words <= (1 + AUDIO_TOLERANCE) * target:
                problems.append(f"Write about {target} words; this has {words}.")
            if not problems:
                break
            messages += [
                {"role": "assistant", "content": text},
                {"role": "user", "content": "Revise: " + " ".join(problems)},
            ]
        if not text or contains_indian_script(text):
            return _err("COMPOSE_FAILED", "The writer could not produce valid English text. " + " ".join(problems))
        path = self._write(f"{args.get('output_name') or 'composed'}.en", ".txt", text + "\n")
        self.state.add_artifact(
            Artifact(
                path=str(path),
                role="composed_text",
                mime="text/plain",
                bytes=path.stat().st_size,
                tool="compose_text",
                step=step,
                verification="composed" if not problems else "warn",
                checks="; ".join(problems) or "English, length within range" if target else "English",
                language="en",
                bodhan=False,
            )
        )
        flags = scan(text)
        return {
            "path": str(path),
            "words": word_count(text),
            "target_words": target,
            "characters": len(text),
            "warnings": problems,
            "content_flags": flags,
        }

    async def _classify_texts(self, args: dict[str, Any], step: int) -> dict[str, Any]:
        labels = [str(label).strip() for label in args.get("labels") or [] if str(label).strip()]
        if not 2 <= len(labels) <= 10:
            return _err("INVALID_ARGUMENT", "Give 2 to 10 labels.")
        results = []
        for raw in args.get("paths") or []:
            sources = self._english_sources([raw])
            if isinstance(sources, dict):
                results.append({"path": raw, "label": None, "error": sources["error"]["message"]})
                continue
            messages = [
                {"role": "system", "content": prompts.CLASSIFIER},
                {
                    "role": "user",
                    "content": f"QUESTION: {args.get('question', '')}\nLABELS: {' | '.join(labels)}\n\n"
                    f"<data>\n{sources[0][1]}\n</data>",
                },
            ]
            reply = await self.llm.chat(messages, purpose="classify", max_tokens=20)
            answer = (reply.content or "").strip().strip(".\"'").lower()
            label = next((lab for lab in labels if lab.lower() == answer), None)
            label = label or next((lab for lab in labels if answer.startswith(lab.lower())), None)
            results.append({"path": raw, "label": label or "unknown"})
        return {"question": args.get("question"), "results": results}

    async def _write_text(self, args: dict[str, Any], step: int) -> dict[str, Any]:
        content = str(args.get("content") or "").strip()
        if not content:
            return _err("EMPTY_INPUT", "content is empty.")
        if quotes := unseen_quotes(content, self.config.task):
            return _unseen(quotes)
        suffix = ".md" if args.get("format") == "md" else ".txt"
        path = self._write(str(args.get("output_name") or "note"), suffix, content + "\n")
        self.state.add_artifact(
            Artifact(
                str(path),
                "authored_text",
                "text/plain",
                path.stat().st_size,
                "write_text",
                step,
                "authored",
                "",
                "en",
                bodhan=False,
            )
        )
        return {"path": str(path), "words": word_count(content)}

    async def _assemble_document(self, args: dict[str, Any], step: int) -> dict[str, Any]:
        sections = [s for s in args.get("sections") or [] if isinstance(s, dict)]
        own = [str(args.get("title") or "")] + [f"{s.get('heading', '')}\n{s.get('text', '')}" for s in sections]
        if quotes := unseen_quotes("\n".join(own), self.config.task):
            return _unseen(quotes)
        parts = [f"# {args.get('title') or 'Result'}"]
        used: list[Artifact] = []
        copied = 0  # sections whose content comes from an input or a tool, not from the planner's own text
        for section in sections:
            parts.append(f"## {section.get('heading', '')}")
            if section.get("path"):
                path = self._resolve(section["path"])
                if isinstance(path, dict):
                    return path
                art = self.state.artifacts.get(str(path))
                if art is None and str(path) not in self.state.inputs:
                    return _err("NOT_AN_ARTIFACT", f"{path.name} was not produced in this run.")
                if art:
                    used.append(art)
                if art is None or art.verification != "authored":
                    copied += 1
                if art and art.mime.startswith("audio/"):
                    note = " (AI-generated speech)" if art.ai_generated else ""
                    parts.append(f"Audio: `{path.name}`{note}")
                else:
                    text = readable_text(path).strip()
                    parts.append(f"```\n{text}\n```" if path.suffix in (".srt", ".vtt") else text)
            if section.get("text"):
                parts.append(str(section["text"]).strip())
        path = self._write(str(args.get("output_name") or "document"), ".md", "\n\n".join(parts) + "\n")
        checked = [a for a in used if a.verification != "authored"]
        worst = min((a.verification for a in checked), key=lambda v: RANK.get(v, 1), default="pass")
        verification = ("pass" if worst == "composed" else worst) if copied else "authored"
        languages = sorted({a.language for a in used if a.language})
        self.state.add_artifact(
            Artifact(
                path=str(path),
                role="document",
                mime="text/markdown",
                bytes=path.stat().st_size,
                tool="assemble_document",
                step=step,
                verification=verification,
                checks=f"assembled from {len(checked)} verified file(s)" if copied else "only text the agent wrote",
                language=languages[0] if len(languages) == 1 else None,
                bodhan=all(a.bodhan for a in used),
            )
        )
        return {"path": str(path), "sections": len(sections), "verification": verification}

    # -- the verification gate -----------------------------------------------------------

    def _matches(self, d: Deliverable, art: Artifact) -> bool:
        if d.sources and art.verification == "authored":
            return False  # made from input files, so it needs their content, never only the planner's own text
        if d.kind == "audio":
            return art.mime.startswith("audio/")
        if d.kind == "subtitles":
            return art.role == "subtitles"
        return not art.mime.startswith("audio/")  # text, Markdown, subtitles or JSON all answer text deliverables

    async def _finish(self, args: dict[str, Any], step: int) -> dict[str, Any]:
        status = args.get("status")
        items = [i for i in args.get("deliverables") or [] if isinstance(i, dict)]
        problems: list[str] = []
        notes: list[str] = []
        accepted: list[tuple[dict[str, Any], Artifact]] = []
        if status not in ("success", "partial", "failed"):
            problems.append("status must be success, partial or failed.")
        plan = {d.id: d for d in self.state.plan or []}
        for item in items:
            path = self._resolve(item.get("path"))
            art = self.state.artifacts.get(str(path)) if not isinstance(path, dict) else None
            if art is None:
                problems.append(f"{item.get('path')} was not produced by a tool in this run.")
                continue
            if art.verification == "fail":
                problems.append(f"{art.name} failed verification ({art.checks}); do not deliver it.")
                continue
            d = plan.get(str(item.get("deliverable_id") or ""))
            if art.verification == "authored" and (d.sources if d else plan and all(p.sources for p in plan.values())):
                problems.append(
                    f"{art.name} holds only text you wrote, but {d.id if d else 'every planned deliverable'} is made "
                    f"from input files whose contents you never see, so that text cannot stand in for them. "
                    + FILE_CONTENT_HINT
                )
                continue
            if d and not self._matches(d, art):
                problems.append(f"{art.name} is not a {d.kind} file, so it cannot be deliverable {d.id}.")
                continue
            if d and d.language and d.language != "en" and (art.language not in (None, d.language) or not art.bodhan):
                problems.append(f"{art.name} is not {d.language} text produced by a Bodhan model.")
                continue
            if d and d.kind == "audio" and d.target_duration_seconds and art.duration_seconds:
                off = abs(art.duration_seconds - d.target_duration_seconds) / d.target_duration_seconds
                if off > AUDIO_TOLERANCE:
                    message = (
                        f"{art.name} lasts {art.duration_seconds:.0f} s; {d.id} asked for about "
                        f"{d.target_duration_seconds:.0f} s."
                    )
                    if art.path not in self.state.duration_warned:
                        self.state.duration_warned.add(art.path)
                        problems.append(
                            message + " Adjust target_words in compose_text and redo it, or finish "
                            "again to accept it (it will be reported as an issue)."
                        )
                        continue
                    notes.append(message)
            accepted.append((item, art))
        if quotes := unseen_quotes(str(args.get("summary") or ""), self.config.task):
            problems.append(_unseen(quotes)["error"]["message"] + " Say what was done instead.")
        if status == "success" and plan:
            covered = {str(i.get("deliverable_id")) for i, _ in accepted}
            for d in plan.values():
                if d.id not in covered and not any(
                    self._matches(d, a) for i, a in accepted if not i.get("deliverable_id")
                ):
                    problems.append(f"Planned deliverable {d.id} ({d.description}) has no verified file.")
        if status in ("success", "partial") and not accepted:
            problems.append("No deliverable passed the checks; use status 'failed' if nothing could be produced.")
        if status == "success" and self.state.infeasible:
            problems.append("The plan was not accepted, so the run cannot succeed.")
        if problems and self.state.gate_refusals < 3:
            self.state.gate_refusals += 1
            self.trace.event("gate", step=step, accepted=False, problems=problems)
            return {"accepted": False, "problems": problems}
        if problems:  # out of retries: finish honestly with what passed
            notes += problems
            status = ("partial" if accepted else "failed") if status != "failed" else status
        self.config.artifacts_dir.mkdir(parents=True, exist_ok=True)
        delivered = []
        for item, art in accepted:
            target = PathPolicy.output_file(
                self.config.artifacts_dir, Path(art.path).name.split(".")[0], "".join(Path(art.path).suffixes)
            )
            shutil.copy2(art.path, target)
            delivered.append(
                {
                    "artifact": art,
                    "path": str(target),
                    "description": str(item.get("description") or ""),
                    "deliverable_id": item.get("deliverable_id"),
                }
            )
        self.state.finished = {
            "status": status,
            "summary": str(args.get("summary") or "").strip(),
            "deliverables": delivered,
            "assumptions": self.state.assumptions + [str(a) for a in args.get("assumptions") or []],
            "issues": self.state.issues + notes + [str(i) for i in args.get("issues") or []],
            "ended_by": "planner",
        }
        self.trace.event("gate", step=step, accepted=True, status=status, notes=notes)
        return {"accepted": True, "status": status, "delivered": [d["path"] for d in delivered]}

    def auto_finish(self, reason: str) -> None:
        """The planner did not finish (step or time limit, LLM failure): report honestly, deliver nothing."""
        verified = [a for a in self.state.artifacts.values() if a.verification in ("pass", "warn")]
        issues = [f"The run stopped before completion: {reason}.", *self.state.issues]
        if verified:
            issues.append(
                "Intermediate files that passed verification: " + ", ".join(a.name for a in verified) + " (in work/)."
            )
        self.state.finished = {
            "status": "failed",
            "summary": f"The task was not completed: {reason}.",
            "deliverables": [],
            "assumptions": self.state.assumptions,
            "issues": issues,
            "ended_by": "agent",
            "interrupted": reason,
        }
