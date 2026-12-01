"""build_subtitles: timed segments (or an existing SRT/VTT) to readable SRT or WebVTT. Plain code, free."""

import json
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from ..core import subtitles
from ..core.paths import read_text_file
from ..errors import ErrorCode, ToolFailure
from ..models import Check, OutputFile, Verification
from ..runtime import Runtime
from ._common import OutputDir, OutputName, output_file, run_tool, verify, write_text


class SubtitlesResult(BaseModel):
    subtitles_path: str
    format: Literal["srt", "vtt"]
    cues: int
    duration_seconds: float
    language: str | None
    preview: str = Field(description="The first cues of the file.")
    outputs: list[OutputFile]
    verification: Verification


def register(server: MCPServer, rt: Runtime) -> None:
    @server.tool(
        name="build_subtitles",
        title="Build SRT/VTT subtitles",
        description=(
            "Turn timed segments into subtitles: reads a segments JSON from transcribe_audio (use timestamps=true "
            "there for accurate timing) or from translate_text, or an existing SRT/VTT file, and writes SRT or WebVTT "
            "with readable cues: at most `max_lines` lines of `max_chars_per_line` characters, at most "
            "`max_cue_seconds` per cue, no overlaps. Long segments are split across cues by length. Free (no model)."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
        ),
    )
    async def build_subtitles(
        segments_path: Annotated[str, Field(description="A .segments.json file, or an .srt/.vtt file to reformat.")],
        format: Annotated[Literal["srt", "vtt"], Field(description="Subtitle format to write.")] = "srt",
        max_chars_per_line: Annotated[int, Field(ge=16, le=80)] = 42,
        max_lines: Annotated[int, Field(ge=1, le=3)] = 2,
        max_cue_seconds: Annotated[float, Field(ge=1.0, le=15.0)] = 7.0,
        output_name: OutputName = None,
        output_dir: OutputDir = None,
    ) -> Annotated[CallToolResult, SubtitlesResult]:
        async def body() -> SubtitlesResult:
            file = rt.paths.input_file(segments_path, field="segments_path")
            raw = read_text_file(file)
            language = None
            if subtitles.looks_like_subtitles(raw):
                segments = [{"start": c.start, "end": c.end, "text": c.text} for c in subtitles.parse_subtitles(raw)]
            else:
                try:
                    data = json.loads(raw)
                    segments = data["segments"]
                    language = data.get("language")
                    for s in segments:
                        float(s["start"]), float(s["end"]), str(s["text"])
                except (ValueError, KeyError, TypeError) as exc:
                    raise ToolFailure(
                        ErrorCode.INVALID_ARGUMENT,
                        f"{file.name} is neither a segments JSON file nor SRT/VTT.",
                        hint='Expected {"segments": [{"start": 0.0, "end": 2.5, "text": "..."}]} from transcribe_audio.',
                    ) from exc
            if not any(str(s.get("text", "")).strip() for s in segments):
                raise ToolFailure(ErrorCode.EMPTY_INPUT, f"{file.name} has no text to subtitle.")
            cues = subtitles.build_cues(
                segments, max_chars_per_line=max_chars_per_line, max_lines=max_lines, max_cue_seconds=max_cue_seconds
            )
            rendered = subtitles.render_vtt(cues) if format == "vtt" else subtitles.render_srt(cues)
            issues = subtitles.validate_cues(cues, max_chars_per_line, max_lines)
            out_dir = rt.paths.output_dir_for(output_dir)
            stem = output_name or file.name.split(".")[0]
            if language:
                stem = stem if stem.endswith(f".{language}") else f"{stem}.{language}"
            out = rt.paths.output_file(out_dir, stem, f".{format}")
            write_text(out, rendered)
            source_chars = sum(len(str(s.get("text", "")).split()) for s in segments)
            cue_chars = sum(len(c.text.split()) for c in cues)
            checks = [
                Check(name="cues_valid", passed=not issues, detail="; ".join(issues[:5]) or f"{len(cues)} cues"),
                Check(
                    name="all_text_kept",
                    passed=source_chars == cue_chars,
                    detail=f"{cue_chars} of {source_chars} words in cues",
                ),
            ]
            return SubtitlesResult(
                subtitles_path=str(out),
                format=format,
                cues=len(cues),
                duration_seconds=round(cues[-1].end if cues else 0.0, 2),
                language=language,
                preview="\n\n".join(rendered.split("\n\n")[:3])[:600],
                outputs=[output_file(out, "subtitles", "application/x-subrip" if format == "srt" else "text/vtt")],
                verification=verify(checks),
            )

        return await run_tool("build_subtitles", body)
