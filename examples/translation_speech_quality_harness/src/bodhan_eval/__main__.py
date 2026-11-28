import argparse
from decimal import Decimal
import json
import math
from pathlib import Path
import sys
from .entities import check_glossary
from .numbers import check_numbers
from .script_check import check_script
from .units import check_units
from .formatting import (
    check_latex_delimiters,
    check_markdown_fences,
    check_markdown_tables,
)
from .speech import wav_duration_seconds
from .transcription import transcribe_wav
from .speech_text import normalized_words, speech_differences, word_error_rate  # word allignement / word error rate
from .translation import translate_text
from .synthesis import synthesize_wav
from .judge import judge_translation
from .calibration import evaluate_labels
from .baseline import write_baseline_diff
from .budget import budget_summary, configure_budget
from sacrebleu.metrics import CHRF
from .units import check_units
from .entities import check_glossary
from .formatting import check_latex_delimiters, check_markdown_fences
#from .speech import is_silent_pcm16, wav_duration_seconds
#from .speech import longest_silent_span, wav_duration_seconds

from .speech import (
    longest_silent_span,
    strongest_clipping_window,
    wav_duration_seconds,
)

def main():
    parser = argparse.ArgumentParser(description="Evaluate Bodhan model outputs.")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--langs", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--back-translate", action=argparse.BooleanOptionalAction, default=True
    )
    parser.add_argument(
        "--transcribe", action=argparse.BooleanOptionalAction, default=True
    )
    parser.add_argument(
        "--judge", action=argparse.BooleanOptionalAction, default=True
    )
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--max-cost-inr", type=float)
    parser.add_argument("--judge-estimate-inr", type=float)
    args = parser.parse_args()

    if args.max_cost_inr is not None and (
        not math.isfinite(args.max_cost_inr) or args.max_cost_inr < 0
    ):
        parser.error("--max-cost-inr must be a finite, nonnegative number.")

    if args.judge_estimate_inr is not None and (
        not math.isfinite(args.judge_estimate_inr)
        or args.judge_estimate_inr <= 0
    ):
        parser.error("--judge-estimate-inr must be a finite, positive number.")

    configure_budget(args.max_cost_inr)

    languages = {lang.strip() for lang in args.langs.split(",")}
    args.out.mkdir(parents=True, exist_ok=True)

    summary = {
        "rows_read": 0,
        "invalid_rows": 0,
        "filtered_rows": 0,
        "evaluated_rows": 0,
        "skipped_rows": 0,
        "flagged_rows": 0,
        "by_language": {},
        "by_category": {},
    }

    reference_scorer = CHRF(word_order=2)
    inline_labels = []

    with (
        args.dataset.open(encoding="utf-8") as dataset,
        (args.out / "items.jsonl").open("w", encoding="utf-8") as report,
    ):
        for line_number, line in enumerate(dataset, start=1):
            summary["rows_read"] += 1
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                print(f"Line {line_number}: invalid JSON. Skipping.", file=sys.stderr)
                summary["invalid_rows"] += 1
                continue

            if not isinstance(item, dict):
                print(f"Line {line_number}: expected a JSON object. Skipping.", file=sys.stderr)
                summary["invalid_rows"] += 1
                continue

            invalid_fields = [
                field
                for field in ("id", "source", "lang")
                if not isinstance(item.get(field), str) or not item[field].strip()
            ]
            if invalid_fields:
                fields = ", ".join(invalid_fields)
                print(f"Line {line_number}: missing or invalid {fields}. Skipping.", file=sys.stderr)
                summary["invalid_rows"] += 1
                continue

            if item["lang"] not in languages:
                summary["filtered_rows"] += 1
                continue

            labels = item.get("labels")
            if isinstance(labels, list) and all(
                isinstance(label, dict) and isinstance(label.get("type"), str)
                for label in labels
            ):
                inline_labels.append({
                    "id": item["id"],
                    "lang": item["lang"],
                    "labels": labels,
                })

            result = {
                "id": item["id"],
                "lang": item["lang"],
                "status": "loaded",
                "checks_run": [],
                "flags": [],
            }
            translation = item.get("translation")
            if args.generate and (
                not isinstance(translation, str) or not translation.strip()
            ):
                try:
                    translation = translate_text(item["source"], item["lang"])
                except ValueError as exc:
                    result["translation_generation_error"] = str(exc)
                else:
                    result["translation"] = translation
                    result["translation_origin"] = "generated"
            if isinstance(translation, str) and translation.strip():
                result["checks_run"] = ["number_preservation", "markdown_fences"]
                result["flags"] = check_numbers(item["source"], translation)
                result["checks_run"].append("unit_preservation")
                result["flags"].extend(check_units(item["source"], translation))
                result["flags"].extend(check_markdown_fences(translation))
                result["checks_run"].append("latex_delimiters")
                result["flags"].extend(
                    check_latex_delimiters(item["source"], translation)
                )
                result["checks_run"].append("markdown_tables")
                result["flags"].extend(
                    check_markdown_tables(item["source"], translation)
                )
                script_flags = check_script(item["source"], translation, item["lang"])
                if script_flags is not None:
                    result["checks_run"].append("script_preservation")
                    result["flags"].extend(script_flags)

                glossary = item.get("glossary")
                if isinstance(glossary, dict) and glossary:
                    result["checks_run"].append("glossary_preservation")
                    result["flags"].extend(
                        check_glossary(item["source"], translation, glossary)
                    )

                reference = item.get("reference")
                if isinstance(reference, str) and reference.strip():
                    score = reference_scorer.sentence_score(translation, [reference])
                    result["translation_chrf_plus_plus"] = round(score.score, 2)
                    result["checks_run"].append("reference_chrf_plus_plus")

                if args.back_translate:
                    try:
                        result["back_translation"] = translate_text(translation, "en")
                    except ValueError as exc:
                        result["back_translation_error"] = str(exc)
                    else:
                        result["checks_run"].append("back_translation")

                if args.judge:
                    try:
                        judge_flags, rejected = judge_translation(
                            source=item["source"],
                            translation=translation,
                            language=item["lang"],
                            reference=item.get("reference"),
                            back_translation=result.get("back_translation"),
                            estimated_inr=(
                                Decimal(str(args.judge_estimate_inr))
                                if args.judge_estimate_inr is not None
                                else None
                            ),
                        )
                    except (ValueError, OSError) as exc:
                        result["judge_error"] = str(exc)
                    else:
                        result["checks_run"].append("translation_judge")
                        result["flags"].extend(judge_flags)
                        result["judge_rejected_flags"] = rejected

            # audio = item.get("audio")
            # if isinstance(audio, str) and audio.strip():
            #     # Resolve relative audio paths from the dataset's directory.
            #     audio_path = args.dataset.parent / audio
            audio = item.get("audio")
            audio_path = None
            expected = item.get("speech_text")
            if not isinstance(expected, str) or not expected.strip():
                expected = translation

            if isinstance(audio, str) and audio.strip():
                audio_path = args.dataset.parent / audio
            elif args.generate and isinstance(expected, str) and expected.strip():
                relative_path = Path("audio") / f"line-{line_number}.wav"
                generated_path = args.out / relative_path
                try:
                    wav_bytes = synthesize_wav(expected, item["lang"])
                    generated_path.parent.mkdir(parents=True, exist_ok=True)
                    generated_path.write_bytes(wav_bytes)
                except (ValueError, OSError) as exc:
                    result["audio_generation_error"] = str(exc)
                else:
                    audio_path = generated_path
                    result["audio_origin"] = "generated"
                    result["audio_file"] = relative_path.as_posix()

            if audio_path is not None:
                try:
                    duration = wav_duration_seconds(audio_path)
                except ValueError as exc:
                    result["audio_check_error"] = str(exc)
                else:
                    result["checks_run"].append("audio_duration")
                    result["audio_duration_seconds"] = duration
                    try:
                        span = longest_silent_span(audio_path)
                    except ValueError as exc:
                        result["audio_silence_skip_reason"] = str(exc)
                    else:
                        result["checks_run"].append("audio_silence")
                        if span is not None:
                            start, end = span
                            gap_seconds = end - start
                            entire_clip = start == 0.0 and round(end, 3) == duration
                            if entire_clip or gap_seconds >= 0.35:
                                result["flags"].append({
                                    "category": "garbled_audio",
                                    "severity": "major",
                                    "field": "audio",
                                    "span": [round(start, 3), round(end, 3)],
                                    "span_unit": "seconds",
                                    "evidence": f"Digital silence for {gap_seconds:.2f} seconds.",
                                })
                    try:
                        clipping = strongest_clipping_window(audio_path)
                    except ValueError as exc:
                        result["audio_clipping_skip_reason"] = str(exc)
                    else:
                        result["checks_run"].append("audio_clipping")
                        if clipping is not None:
                            start, end, fraction = clipping
                            if fraction >= 0.01:
                                result["flags"].append({
                                    "category": "garbled_audio",
                                    "severity": "major",
                                    "field": "audio",
                                    "span": [round(start, 3), round(end, 3)],
                                    "span_unit": "seconds",
                                    "evidence": (
                                        f"{fraction:.1%} of samples in this "
                                        "window hit full scale. Possible clipping."
                                    ),
                                })
            if args.transcribe and "audio_duration_seconds" in result:
                duration = result["audio_duration_seconds"]
                if not 0 < duration <= 30:
                    result["transcription_skip_reason"] = "Audio must be over 0 and at most 30 seconds."
                else:
                    try:
                        result["transcript"] = transcribe_wav(audio_path, item["lang"])
                    except ValueError as exc:
                        result["transcription_error"] = str(exc)
                    else:
                        result["checks_run"].append("audio_transcription")

                        wer = (
                            word_error_rate(expected, result["transcript"])
                            if isinstance(expected, str)
                            else None
                        )
                        if wer is None:
                            result["speech_comparison_skip_reason"] = (
                                "No usable expected speech text supplied."
                            )
                        else:
                            result["checks_run"].append("speech_word_error_rate")
                            result["speech_word_error_rate"] = round(wer, 4)
                            result["speech_differences"] = speech_differences(
                                expected, result["transcript"]
                            )
                            result["expected_speech_text"] = expected

                            for difference in result["speech_differences"]:
                                category = difference.get("candidate_category")

                                if category == "speech_omission":
                                    field = "expected_speech_text"
                                    span = difference["expected_span"]
                                    text = difference["expected_text"]
                                    evidence = f"Expected phrase missing from transcript: {text!r}."
                                elif category == "speech_repetition":
                                    field = "transcript"
                                    span = difference["transcript_span"]
                                    text = difference["transcript_text"]
                                    evidence = f"Adjacent phrase repeated in transcript: {text!r}."
                                else:
                                    continue

                                if len(normalized_words(text)) < 2:
                                    continue

                                result["flags"].append({
                                    "category": category,
                                    "severity": "major",
                                    "field": field,
                                    "span": span,
                                    "span_unit": "characters",
                                    "evidence": evidence,
                                })





            if result["checks_run"]:
                summary["evaluated_rows"] += 1
            else:
                result["skip_reason"] = "No usable translation or WAV audio."
                summary["skipped_rows"] += 1
            language_counts = summary["by_language"].setdefault(
                result["lang"],
                {"evaluated_rows": 0, "skipped_rows": 0, "flagged_rows": 0},
            )

            if result["checks_run"]:
                language_counts["evaluated_rows"] += 1
            else:
                language_counts["skipped_rows"] += 1

            if result["flags"]:
                summary["flagged_rows"] += 1
                language_counts["flagged_rows"] += 1

                categories = {flag["category"] for flag in result["flags"]}
                for category in sorted(categories):
                    counts = summary["by_category"].setdefault(
                        category, {"flagged_rows": 0}
                    )
                    counts["flagged_rows"] += 1

            report.write(json.dumps(result, ensure_ascii=False) + "\n")

    summary["budget"] = budget_summary()

    summary_path = args.out / "summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# Bodhan quality evaluation",
        "",
        f"- Rows read: {summary['rows_read']}",
        f"- Invalid rows: {summary['invalid_rows']}",
        f"- Filtered out by language: {summary['filtered_rows']}",
        f"- Evaluated rows: {summary['evaluated_rows']}",
        f"- Skipped rows: {summary['skipped_rows']}",
        f"- Flagged rows: {summary['flagged_rows']}",
        "",
        "## Results by language",
        "",
        "| Language | Evaluated | Skipped | Flagged |",
        "| --- | ---: | ---: | ---: |",
    ]

    for lang, counts in sorted(summary["by_language"].items()):
        lines.append(
            f"| {lang} | {counts['evaluated_rows']} | "
            f"{counts['skipped_rows']} | {counts['flagged_rows']} |"
        )

    lines.extend(["", "## Findings by category", ""])
    if summary["by_category"]:
        for category, counts in sorted(summary["by_category"].items()):
            lines.append(f"- {category}: {counts['flagged_rows']} flagged rows")
    else:
        lines.append("No findings were flagged.")

    lines.extend(["", "See `items.jsonl` for evidence and exact spans."])
    (args.out / "summary.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    calibration = evaluate_labels(
        args.calibration,
        args.out / "items.jsonl",
        inline_labels=inline_labels,
    )
    (args.out / "calibration.json").write_text(
        json.dumps(calibration, indent=2) + "\n",
        encoding="utf-8",
    )

    if args.baseline:
        if not (args.baseline / "items.jsonl").is_file():
            parser.error("--baseline must point to a report folder containing items.jsonl.")
        write_baseline_diff(args.baseline, args.out)


if __name__ == "__main__":
    main()
