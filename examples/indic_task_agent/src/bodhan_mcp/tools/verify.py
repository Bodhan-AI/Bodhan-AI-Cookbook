"""verify_speech and verify_translation: independent checks for audio and translations from anywhere."""

from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp_types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from ..core import langid, metrics
from ..core.paths import text_input
from ..core.pricing import Meter
from ..errors import ErrorCode, ToolFailure
from ..models import Check, Usage, Verification
from ..runtime import Runtime
from ._common import MaxCost, OutputDir, Progress, inline_text, run_tool, verify, write_text
from .transcribe import transcribe_path
from .translate import InputFormat, Script, Translator, UnitOutcome, parse_document, translation_checks
from .translate import TranslationRun as _Run


class SpeechCheckResult(BaseModel):
    audio_path: str
    language: str
    transcript: str | None = Field(description="What Indic-Transcribe heard (inline when short).")
    transcript_path: str
    cer: float = Field(description="Character error rate against the expected text (0 = identical).")
    length_ratio: float = Field(description="Heard length / expected length; well below 1 means omissions.")
    duration_seconds: float
    verification: Verification
    usage: list[Usage]
    cost_inr: float


class TranslationCheckResult(BaseModel):
    target_language: str
    input_format: str
    units: int
    back_translation_similarity: float | None = Field(
        description="Word overlap between the source and the back-translation, 0 to 1 (back_translate=true only)."
    )
    back_translation_path: str | None
    verification: Verification
    usage: list[Usage]
    cost_inr: float
    warnings: list[str]


def register(server: MCPServer, rt: Runtime) -> None:
    @server.tool(
        name="verify_speech",
        title="Check audio against its text",
        description=(
            "Check that an audio file says what it should: transcribes it with Indic-Transcribe and compares the "
            "result with the expected text (character error rate, omissions, repetition loops). Use it for audio "
            "from any source; synthesize_speech already does this per chunk. Price: ₹0.10 per minute of audio."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
        ),
    )
    async def verify_speech(
        audio_path: Annotated[str, Field(description="Audio file to check.")],
        language: Annotated[str, Field(description="Language spoken in the audio, as a code or name.")],
        ctx: Context,
        expected_text: Annotated[str | None, Field(description="The text the audio should say.")] = None,
        expected_text_path: Annotated[str | None, Field(description="File with the text the audio should say.")] = None,
        output_dir: OutputDir = None,
        max_cost_inr: MaxCost = None,
    ) -> Annotated[CallToolResult, SpeechCheckResult]:
        async def body() -> SpeechCheckResult:
            file = rt.paths.input_file(audio_path, field="audio_path")
            lang = rt.caps.require("transcribe", language)
            expected, _ = text_input(rt.paths, expected_text, expected_text_path)
            meter = Meter(max_cost_inr)
            heard = await transcribe_path(rt, file, lang, False, meter, Progress(ctx))
            text = heard.text
            cer = round(metrics.cer(expected, text, drop_digits=True), 3)
            ratio = round(metrics.length_ratio(expected, text), 3)
            checks = [
                Check(name="all_windows_transcribed", passed=not heard.failures, detail=f"{heard.stats.failed} failed"),
                Check(name="intelligible", passed=cer <= 0.35, detail=f"CER {cer:.2f} (pass at 0.35 or below)"),
                Check(name="no_omissions", passed=ratio >= 0.75, detail=f"heard {ratio:.2f}x the expected length"),
                Check(name="no_extra_speech", passed=ratio <= 1.35, severity="warning", detail=f"{ratio:.2f}x"),
                Check(
                    name="no_repetition_loops",
                    passed=not (metrics.looks_repetitive(text) and not metrics.looks_repetitive(expected)),
                    detail="the audio repeats a phrase that the text does not",
                ),
            ]
            out_dir = rt.paths.output_dir_for(output_dir)
            transcript_file = rt.paths.output_file(out_dir, f"{file.stem}.heard", ".txt")
            write_text(transcript_file, text)
            inline, _ = inline_text(text)
            return SpeechCheckResult(
                audio_path=str(file),
                language=lang,
                transcript=inline,
                transcript_path=str(transcript_file),
                cer=cer,
                length_ratio=ratio,
                duration_seconds=heard.duration,
                verification=verify(checks),
                usage=meter.usage(),
                cost_inr=meter.total,
            )

        return await run_tool("verify_speech", body)

    @server.tool(
        name="verify_translation",
        title="Check a translation against its source",
        description=(
            "Check a translation against its source without retranslating it: unit-by-unit alignment (paragraphs, "
            "table cells, subtitle cues), target script, untranslated units, numbers and structure. Free unless "
            "back_translate=true, which translates the translation back into the source language with "
            "Indic-Translate and scores the overlap with the source (₹0.20 per 10,000 output tokens)."
        ),
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
        ),
    )
    async def verify_translation(
        target_language: Annotated[str, Field(description="Language the translation should be in.")],
        ctx: Context,
        source_text: Annotated[str | None, Field(description="Source text (short).")] = None,
        source_path: Annotated[str | None, Field(description="Source text file.")] = None,
        translation_text: Annotated[str | None, Field(description="Translated text (short).")] = None,
        translation_path: Annotated[str | None, Field(description="Translated text file.")] = None,
        input_format: Annotated[InputFormat, Field(description="Format of both texts; 'auto' detects it.")] = "auto",
        script: Annotated[Script, Field(description="Script the translation should use.")] = "native",
        back_translate: Annotated[
            bool, Field(description="Also translate back into the source language and measure the overlap.")
        ] = False,
        output_dir: OutputDir = None,
        max_cost_inr: MaxCost = None,
    ) -> Annotated[CallToolResult, TranslationCheckResult]:
        async def body() -> TranslationCheckResult:
            target = rt.caps.require("translate", target_language, field="target_language")
            source, _ = text_input(rt.paths, source_text, source_path)
            translation, _ = text_input(rt.paths, translation_text, translation_path)
            src_doc = parse_document(source, input_format)
            out_doc = parse_document(translation, src_doc.fmt)
            if len(src_doc.units) != len(out_doc.units):
                raise ToolFailure(
                    ErrorCode.INVALID_ARGUMENT,
                    f"The texts do not align: the source has {len(src_doc.units)} units ({src_doc.fmt}) and the "
                    f"translation has {len(out_doc.units)}.",
                    hint="Paragraphs, table cells or cues are compared one to one; pass matching documents.",
                )
            translator = Translator(rt, target, script, Meter(None), Progress(None))
            outcomes: list[UnitOutcome | ToolFailure] = []
            for src_unit, out_unit in zip(src_doc.units, out_doc.units, strict=True):
                issues = []
                if translator.wrong_script(out_unit):
                    issues.append("wrong_script")
                if metrics.normalize_for_compare(src_unit) == metrics.normalize_for_compare(out_unit):
                    issues.append("unchanged")
                outcomes.append(
                    UnitOutcome(out_unit, "translated" if issues or out_unit != src_unit else "kept", issues)
                )
            run = _Run(src_doc, outcomes, translation, source)
            checks, _, warnings = translation_checks(run, target)
            checks = [c for c in checks if c.name not in ("no_truncation", "structure_preserved")]
            similarity = None
            back_file = None
            meter = Meter(max_cost_inr)
            if back_translate:
                guess = langid.guess_language(source[:20000])
                back_target = guess.code if guess.code and rt.caps.supports("translate", guess.code) else "en"
                back = Translator(rt, back_target, "native", meter, Progress(ctx))
                pieces = [await back.unit(u) for u in out_doc.units]
                back_text = "\n\n".join(p.text for p in pieces)
                similarity = round(metrics.similarity(source, back_text), 3)
                out_dir = rt.paths.output_dir_for(output_dir)
                back_file = rt.paths.output_file(out_dir, f"back_translation.{back_target}", ".txt")
                write_text(back_file, back_text)
                checks.append(
                    Check(
                        name="back_translation_overlap",
                        passed=similarity >= 0.45,
                        severity="warning",
                        detail=f"{similarity:.2f} word overlap with the source after translating back to {back_target}",
                    )
                )
            return TranslationCheckResult(
                target_language=target,
                input_format=src_doc.fmt,
                units=len(src_doc.units),
                back_translation_similarity=similarity,
                back_translation_path=str(back_file) if back_file else None,
                verification=verify(checks),
                usage=meter.usage(),
                cost_inr=meter.total,
                warnings=warnings,
            )

        return await run_tool("verify_translation", body)


__all__ = ["Literal", "register"]
