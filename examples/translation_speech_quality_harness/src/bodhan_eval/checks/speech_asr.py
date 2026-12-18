"""ASR-alignment speech checks: omitted/truncated speech, garbling, abrupt end, clipping.

The expected text (the translation, numbers masked because TTS reads them as words) is aligned
to the Bodhan ASR transcript at word level. Bodhan ASR returns no timestamps, so audio spans
are an estimate: words are placed proportionally over the voiced duration. The span is therefore
approximate and the evidence says so.
"""

import re

import jiwer

from ..audio import WavData, clipping_ratio, voiced_regions
from ..config import CHECK_DEFAULTS, CHECK_THRESHOLDS
from ..models import Flag

_NUM = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")
_INDIC_DIGITS = re.compile(r"[०-९০-৯୦-୯௦-௯౦-౯೦-೯൦-൯]+")
_FINAL_PUNCT = ("।", ".", "!", "?", "۔")


def words(text: str) -> list[str]:
    masked = _INDIC_DIGITS.sub("<NUM>", _NUM.sub("<NUM>", text))
    return re.findall(r"\w+", masked.casefold(), flags=re.UNICODE)


def _time_of(word_index: int, total_words: int, voiced: list[tuple[float, float]]) -> float:
    """Estimated time of a word boundary: proportional over voiced time only."""
    voiced_total = sum(end - start for start, end in voiced)
    target = voiced_total * (word_index / total_words if total_words else 0.0)
    for start, end in voiced:
        if target <= end - start:
            return start + target
        target -= end - start
    return voiced[-1][1] if voiced else 0.0


def _flag(category: str, span: tuple[float, float], detector: str, confidence_key: str,
          evidence: dict, *, strong: bool) -> Flag:
    return Flag(
        category=category,
        severity="major" if strong else "minor",
        modality="speech",
        audio_span_s=(round(span[0], 6), round(span[1], 6)),
        evidence={"audio_span_is_estimate": True, **evidence},
        detectors=[detector],
        confidence=CHECK_DEFAULTS["confidence"][confidence_key],
        suppressed_reason=None if strong else "single_noisy_signal",
    )


def asr_alignment_flags(expected_text: str, transcript: str, wav: WavData) -> list[Flag]:
    ref = words(expected_text)
    hyp = words(transcript)
    if len(ref) < int(CHECK_THRESHOLDS["speech_min_ref_words"]["value"]):
        return []
    voiced = voiced_regions(wav)
    if not voiced:
        return []  # all-silent audio is the silence check's finding, not an ASR comparison
    # An empty transcript is ambiguous (nothing spoken vs. ASR returned nothing), so the
    # word-level comparison abstains; the silence, abrupt-end and clipping checks still run.
    deletions: list[tuple[int, int]] = []
    wer = 0.0
    if hyp:
        output = jiwer.process_words(" ".join(ref), " ".join(hyp))
        deletions = [
            (c.ref_start_idx, c.ref_end_idx) for c in output.alignments[0] if c.type == "delete"
        ]
        wer = float(output.wer)
    min_run = int(CHECK_THRESHOLDS["speech_omission_min_run"]["value"])
    tail_min_run = int(CHECK_THRESHOLDS["speech_omission_tail_min_run"]["value"])
    min_frac = CHECK_THRESHOLDS["speech_omission_fraction"]["value"]
    flags: list[Flag] = []
    tail_start = None
    for start, end in deletions:
        run = end - start
        at_tail = end == len(ref)
        if run < (tail_min_run if at_tail else min_run):
            continue
        if at_tail:
            tail_start = start
        frac = run / len(ref)
        span_start = _time_of(start, len(ref), voiced)
        span_end = wav.duration_s if at_tail else _time_of(end, len(ref), voiced)
        flags.append(_flag(
            "speech_omission", (span_start, span_end), "asr_alignment", "speech_asr_alignment",
            {"deleted_words": run, "expected_words": len(ref), "deleted_fraction": round(frac, 6),
             "position": "tail" if at_tail else "middle"},
            strong=frac >= min_frac,
        ))
    if hyp and wer >= CHECK_THRESHOLDS["speech_garbled_wer"]["value"]:
        flags.append(_flag(
            "garbled", (voiced[0][0], voiced[-1][1]), "asr_wer", "speech_asr_alignment",
            {"wer": round(wer, 6)}, strong=False,
        ))
    # Abrupt end: voiced audio runs to the end of the file although the text ends a sentence.
    last_end = voiced[-1][1]
    if (
        expected_text.rstrip().endswith(_FINAL_PUNCT)
        and wav.duration_s - last_end <= CHECK_THRESHOLDS["speech_abrupt_end_s"]["value"]
    ):
        corroborated = tail_start is not None
        flags.append(_flag(
            "speech_omission", (max(0.0, last_end - CHECK_THRESHOLDS["speech_abrupt_window_s"]["value"]), wav.duration_s), "abrupt_end",
            "speech_abrupt_end",
            {"trailing_silence_s": round(wav.duration_s - last_end, 6),
             "corroborated_by_tail_deletion": corroborated},
            strong=corroborated,
        ))
    clipped = clipping_ratio(wav)
    if clipped >= CHECK_THRESHOLDS["speech_clipping_fraction"]["value"]:
        flags.append(_flag(
            "garbled", (0.0, wav.duration_s), "clipping", "speech_clipping",
            {"clipped_fraction": round(clipped, 6)}, strong=False,
        ))
    return flags
