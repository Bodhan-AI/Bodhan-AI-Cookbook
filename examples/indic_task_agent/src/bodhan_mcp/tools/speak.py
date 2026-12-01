"""synthesize_speech: Indic-Speak for text of any length, each chunk checked by back-transcription."""

from dataclasses import dataclass, field
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp_types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from ..core import langid, media, metrics, pricing, textseg
from ..core import markdown as md
from ..core.paths import text_input
from ..core.pricing import Meter
from ..errors import ErrorCode, ToolFailure
from ..models import Check, OutputFile, Usage, Verification
from ..runtime import Runtime
from ._common import MaxCost, OutputDir, OutputName, Progress, gather_settled, output_file, run_tool, write_text
from ._common import verify as summarize_checks  # the tool has a `verify` parameter

OUTPUT_RATE = 24000
CHARS_PER_SECOND = 14.0  # typical speaking rate, used only for plausibility checks and estimates
SUB_PAUSE_MS = 120
ChunkStatus = Literal["pass", "warn", "fail", "unverified"]


@dataclass
class Piece:
    text: str
    pcm: bytes
    seconds: float
    status: ChunkStatus
    cer: float | None
    length_ratio: float | None
    repaired: bool = False
    issues: list[str] = field(default_factory=list)


class ChunkReport(BaseModel):
    index: int
    characters: int
    seconds: float
    status: ChunkStatus
    cer: float | None = Field(description="Character error rate of the back-transcription against the text.")
    length_ratio: float | None = Field(description="Back-transcription length / text length; low means omissions.")
    repaired: bool = Field(description="Re-synthesised in smaller pieces after a failed check.")


class SpeechResult(BaseModel):
    audio_path: str
    format: Literal["mp3", "wav"]
    duration_seconds: float
    language: str
    voice: str
    voice_gender: str
    style: str | None
    characters: int
    chunks: int
    repaired_chunks: int
    spoken_text_path: str = Field(description="The exact text that was spoken (Markdown markup removed).")
    ai_generated: bool = True
    label: str = Field(description="Disclosure to show wherever the audio is used.")
    verification: Verification
    chunk_reports: list[ChunkReport]
    outputs: list[OutputFile]
    usage: list[Usage]
    cost_inr: float
    warnings: list[str]


def grade(cer: float, length_ratio: float, repetitive: bool) -> ChunkStatus:
    if repetitive:
        return "fail"
    if cer <= 0.25 and 0.75 <= length_ratio <= 1.3:
        return "pass"
    if cer <= 0.45 and 0.6 <= length_ratio <= 1.6:
        return "warn"
    return "fail"


def smaller_pieces(text: str) -> list[str]:
    """Split a chunk for a repair attempt: sentences, then clauses, then halves of the words."""
    sentences = textseg.split_sentences(text)
    if len(sentences) > 1:
        return sentences
    clauses = textseg.split_to_fit(text, max(40, len(text) // 2))
    if len(clauses) > 1:
        return clauses
    words = text.split()
    if len(words) >= 8:
        return [" ".join(words[: len(words) // 2]), " ".join(words[len(words) // 2 :])]
    return [text]


def check_script(rt: Runtime, text: str, language: str) -> None:
    script, share = langid.dominant_script(text)
    allowed = langid.LANGUAGE_SCRIPTS.get(language, frozenset())
    if script and allowed and script not in allowed and share >= 0.5:
        raise ToolFailure(
            ErrorCode.LANGUAGE_MISMATCH,
            f"The text is mostly in {script} script, but {rt.caps.name(language)} ({language}) is written in "
            f"{' or '.join(sorted(allowed))} script. Indic-Speak reads text; it does not translate.",
            hint=f"Translate it first with translate_text(target_language='{language}'), then pass the translation here.",
            details={"text_script": script, "language": language},
        )


class Synthesizer:
    def __init__(
        self, rt: Runtime, language: str, voice: str, style: str | None, verify_audio: bool, meter: Meter
    ) -> None:
        self.rt, self.language, self.voice, self.style = rt, language, voice, style
        self.verify_audio, self.meter = verify_audio, meter
        self.warnings: list[str] = []

    async def _decode(self, audio: bytes) -> bytes:
        try:
            pcm, rate = media.read_wav(audio)
        except Exception:
            return await media.wav_to_pcm(self.rt.ffmpeg, audio, OUTPUT_RATE)
        return await media.resample_pcm(self.rt.ffmpeg, pcm, rate, OUTPUT_RATE)

    async def render(self, text: str, depth: int = 0) -> list[Piece]:
        speech = await self.rt.client.speak(text, self.voice, self.language, self.style, self.meter)
        pcm = await self._decode(speech.audio)
        seconds = media.pcm_seconds(pcm, OUTPUT_RATE)
        issues: list[str] = []
        expected = len(text) / CHARS_PER_SECOND
        if media.rms_dbfs(pcm) < -55:
            issues.append("silent")
        if not 0.3 * expected <= seconds <= 3.0 * expected + 1.5:
            issues.append(f"duration {seconds:.1f} s for {len(text)} characters")
        status: ChunkStatus = "unverified"
        cer = ratio = None
        if self.verify_audio and "silent" not in issues:
            wav16 = media.pcm_to_wav(await media.resample_pcm(self.rt.ffmpeg, pcm, OUTPUT_RATE, 16000), 16000)
            back = await self.rt.client.transcribe(wav16, seconds, self.language, self.meter)
            cer = round(metrics.cer(text, back.text, drop_digits=True), 3)
            ratio = round(metrics.length_ratio(text, back.text), 3)
            repetitive = metrics.looks_repetitive(back.text) and not metrics.looks_repetitive(text)
            status = grade(cer, ratio, repetitive)
            if repetitive:
                issues.append("repetition")
        if issues:
            status = "fail"
        piece = Piece(text, pcm, seconds, status, cer, ratio, repaired=depth > 0, issues=issues)
        if status != "fail" or depth >= 2:
            return [piece]
        parts = smaller_pieces(text)
        if len(parts) < 2:
            return [piece]
        try:
            sub = [p for part in parts for p in await self.render(part, depth + 1)]
        except ToolFailure as failure:
            if failure.code is not ErrorCode.BUDGET_EXCEEDED:
                raise
            self.warnings.append(f"A failed {len(text)}-character chunk was not repaired because of max_cost_inr.")
            return [piece]
        # Keep the repair if it passes, removes a hard defect, or is simply more faithful than the original.
        sub_cers = [p.cer for p in sub if p.cer is not None]
        improved = (
            all(p.status != "fail" for p in sub)
            or (bool(piece.issues) and not any(p.issues for p in sub))
            or (bool(sub_cers) and cer is not None and sum(sub_cers) / len(sub_cers) < cer)
        )
        if improved:
            for p in sub:
                p.repaired = True
            return sub
        return [piece]


DESCRIPTION = (
    "Speak text aloud with Bodhan Indic-Speak (23 languages; voices from a fixed library, chosen by name or gender; "
    "optional speaking style). The text must already be in the target language: translate it first otherwise. Any "
    "length: text is split into sentence-aligned chunks of about 250 characters, synthesised in parallel and joined "
    "with natural pauses; Markdown is read as plain prose. With verify=true (default) every chunk is "
    "back-transcribed with Indic-Transcribe and compared with its text; failing chunks are re-synthesised in smaller "
    "pieces. Writes an MP3 (or WAV) tagged as AI-generated, plus the exact spoken text. "
    "Price: ₹6 per 10,000 characters, the most expensive model, so avoid repeated calls."
)


def register(server: MCPServer, rt: Runtime) -> None:
    @server.tool(
        name="synthesize_speech",
        title="Speak text (Indic-Speak)",
        description=DESCRIPTION,
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True
        ),
    )
    async def synthesize_speech(
        language: Annotated[
            str, Field(description="Language of the text and the speech, as a code or name ('bn', 'Bengali').")
        ],
        ctx: Context,
        text: Annotated[str | None, Field(description="Text to speak (short text). Use text_path for files.")] = None,
        text_path: Annotated[str | None, Field(description="UTF-8 text or Markdown file to speak.")] = None,
        voice: Annotated[
            str | None, Field(description="Voice name from list_capabilities, e.g. 'Ishita'. Overrides voice_gender.")
        ] = None,
        voice_gender: Annotated[
            Literal["female", "male"] | None, Field(description="Pick the language's default voice of this gender.")
        ] = None,
        style: Annotated[
            str | None,
            Field(
                description="Speaking style, e.g. 'news', 'educational lecture', \"children's stories\". Omit for neutral."
            ),
        ] = None,
        output_format: Annotated[Literal["mp3", "wav"], Field(description="Audio container for the result.")] = "mp3",
        verify: Annotated[
            bool, Field(description="Back-transcribe every chunk to check nothing was skipped, garbled or repeated.")
        ] = True,
        output_name: OutputName = None,
        output_dir: OutputDir = None,
        max_cost_inr: MaxCost = None,
    ) -> Annotated[CallToolResult, SpeechResult]:
        async def body() -> SpeechResult:
            lang = rt.caps.require("speak", language)
            chosen_voice, gender = rt.caps.resolve_voice(lang, voice, voice_gender)
            chosen_style = rt.caps.resolve_style(style)
            raw, source_path = text_input(rt.paths, text, text_path)
            spoken = md.to_speech_text(raw) if md.looks_like_markdown(raw) else textseg.normalize_text(raw)
            if not textseg.has_letters(spoken):
                raise ToolFailure(ErrorCode.EMPTY_INPUT, "The text has nothing to speak.")
            check_script(rt, spoken, lang)
            chunks = textseg.chunk_for_speech(spoken, rt.settings.tts_max_chars)
            characters = sum(len(c.text) for c in chunks)
            meter = Meter(max_cost_inr)
            estimate = pricing.speak_cost(characters)
            if verify:
                estimate += pricing.transcribe_cost(characters / CHARS_PER_SECOND)
            meter.check_estimate(estimate, f"Speaking {characters} characters")
            progress = Progress(ctx, total=len(chunks))
            synth = Synthesizer(rt, lang, chosen_voice, chosen_style, verify, meter)

            async def one(chunk: textseg.SpeechChunk) -> list[Piece]:
                pieces = await synth.render(chunk.text)
                await progress.advance()
                return pieces

            results = await gather_settled(one(c) for c in chunks)
            failures = [r for r in results if isinstance(r, ToolFailure)]
            if failures:
                done = len(chunks) - len(failures)
                first = failures[0]
                raise ToolFailure(
                    first.code,
                    f"{len(failures)} of {len(chunks)} chunks could not be synthesised: {first.message}",
                    hint=(first.hint or "")
                    + f" The {done} finished chunk(s) are cached, so a retry only pays for the rest.",
                    retryable=first.retryable,
                    details=first.details,
                )

            pcm_parts: list[bytes] = []
            reports: list[ChunkReport] = []
            for chunk, pieces in zip(chunks, results, strict=True):
                for i, piece in enumerate(pieces):
                    pcm_parts.append(piece.pcm)
                    last = i == len(pieces) - 1
                    pcm_parts.append(media.silence_pcm(OUTPUT_RATE, chunk.pause_after_ms if last else SUB_PAUSE_MS))
                    reports.append(
                        ChunkReport(
                            index=len(reports),
                            characters=len(piece.text),
                            seconds=round(piece.seconds, 2),
                            status=piece.status,
                            cer=piece.cer,
                            length_ratio=piece.length_ratio,
                            repaired=piece.repaired,
                        )
                    )
            pcm = b"".join(pcm_parts)
            duration = media.pcm_seconds(pcm, OUTPUT_RATE)

            out_dir = rt.paths.output_dir_for(output_dir)
            stem = output_name or (source_path.name.split(".")[0] if source_path else "speech")
            audio_file = rt.paths.output_file(out_dir, f"{stem}.{lang}", f".{output_format}")
            tags = {
                "title": stem,
                "artist": f"{chosen_voice} (AI voice, Bodhan Indic-Speak)",
                "comment": media.AI_LABEL,
                "genre": "Speech",
            }
            await media.write_audio(rt.ffmpeg, pcm, OUTPUT_RATE, audio_file, output_format, tags)
            text_file = rt.paths.output_file(out_dir, f"{stem}.{lang}.spoken", ".txt")
            write_text(text_file, spoken)

            statuses = [r.status for r in reports]
            failed = statuses.count("fail")
            warned = statuses.count("warn")
            cers = [r.cer for r in reports if r.cer is not None]
            expected = characters / CHARS_PER_SECOND
            checks = [
                Check(
                    name="back_transcription",
                    passed=verify,
                    severity="warning",
                    detail="every chunk back-transcribed" if verify else "skipped (verify=false)",
                ),
                Check(
                    name="chunks_intelligible",
                    passed=failed == 0,
                    detail=f"{failed} of {len(reports)} chunk(s) failed (garbled, words missing or repeated)"
                    if failed
                    else f"mean CER {sum(cers) / len(cers):.2f}"
                    if cers
                    else "",
                ),
                Check(
                    name="chunks_clean", passed=warned == 0, severity="warning", detail=f"{warned} chunk(s) marginal"
                ),
                Check(
                    name="duration_plausible",
                    passed=0.4 * expected <= duration <= 2.5 * expected + 2,
                    severity="warning",
                    detail=f"{duration:.1f} s for {characters} characters",
                ),
            ]
            repaired = sum(1 for pieces in results if any(p.repaired for p in pieces))
            if lang == "en":
                synth.warnings.append(rt.caps.models["speak"]["voice_notes"]["en"])
            return SpeechResult(
                audio_path=str(audio_file),
                format=output_format,
                duration_seconds=round(duration, 2),
                language=lang,
                voice=chosen_voice,
                voice_gender=gender,
                style=chosen_style,
                characters=characters,
                chunks=len(chunks),
                repaired_chunks=repaired,
                spoken_text_path=str(text_file),
                label=media.AI_LABEL,
                verification=summarize_checks(checks),
                chunk_reports=reports[:100],
                outputs=[output_file(audio_file, "audio"), output_file(text_file, "spoken_text")],
                usage=meter.usage(),
                cost_inr=meter.total,
                warnings=synth.warnings,
            )

        return await run_tool("synthesize_speech", body)
