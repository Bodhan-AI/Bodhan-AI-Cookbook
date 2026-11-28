import json
import math
from pathlib import Path


def read_jsonl(path: Path):
    with path.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                yield json.loads(line)

def is_text_span(span) -> bool:
    return (
        isinstance(span, list)
        and len(span) == 2
        and all(type(value) is int for value in span)
        and 0 <= span[0] < span[1]
    )


def span_coordinates(finding: dict) -> tuple[str, str] | None:
    field = finding.get("field")
    span = finding.get("span")

    if field in ("source", "translation", "expected_speech_text", "transcript"):
        if finding.get("span_unit", "characters") == "characters" and is_text_span(span):
            return field, "characters"

    if field == "audio" and finding.get("span_unit") == "seconds":
        if (
            isinstance(span, list)
            and len(span) == 2
            and all(
                type(value) is int
                or (type(value) is float and math.isfinite(value))
                for value in span
            )
            and 0 <= span[0] < span[1]
        ):
            return field, "seconds"

    return None

    
def evaluate_labels(
    labels_path: Path | None, items_path: Path, *, inline_labels=()
) -> dict:
    predictions = {
        (row["id"], row["lang"]): row
        for row in read_jsonl(items_path)
    }

    counts = {}
    matched_rows = 0
    unmatched_rows = 0
    localization_checked = 0
    localization_overlapped = 0
    reviewed_clean_rows = 0
    flagged_clean_rows = 0

    labels_by_item = {
        (row["id"], row["lang"]): row for row in inline_labels
    }
    if labels_path is not None:
        for row in read_jsonl(labels_path):
            labels_by_item[(row["id"], row["lang"])] = row

    for row in labels_by_item.values():
        result = predictions.get((row["id"], row["lang"]))
        if result is None:
            unmatched_rows += 1
            continue

        matched_rows += 1
        if row["labels"] == [] and result.get("checks_run"):
            reviewed_clean_rows += 1
            if result["flags"]:
                flagged_clean_rows += 1
        expected = {label["type"] for label in row["labels"]}
        predicted = {flag["category"] for flag in result["flags"]}

        for label in row["labels"]:
            coordinates = span_coordinates(label)
            if coordinates is None or label["type"] not in predicted:
                continue

            localization_checked += 1
            start, end = label["span"]

            for flag in result["flags"]:
                if flag["category"] != label["type"]:
                    continue
                if span_coordinates(flag) != coordinates:
                    continue

                predicted_start, predicted_end = flag["span"]
                if max(start, predicted_start) < min(end, predicted_end):
                    localization_overlapped += 1
                    break

        for category in sorted(expected | predicted):

            scores = counts.setdefault(
                category, {"true_positive": 0, "false_positive": 0, "false_negative": 0}
            )
            if category in expected and category in predicted:
                scores["true_positive"] += 1
            elif category in predicted:
                scores["false_positive"] += 1
            else:
                scores["false_negative"] += 1

    for scores in counts.values():
        tp = scores["true_positive"]
        predicted_total = tp + scores["false_positive"]
        expected_total = tp + scores["false_negative"]
        scores["precision"] = tp / predicted_total if predicted_total else None
        scores["recall"] = tp / expected_total if expected_total else None

    return {
        "matched_labeled_rows": matched_rows,
        "unmatched_labeled_rows": unmatched_rows,
        "by_category": counts,
        "localization": {
            "checked_spans": localization_checked,
            "overlapping_spans": localization_overlapped,
            "overlap_rate": (
                localization_overlapped / localization_checked
                if localization_checked else None
            ),
        },
        "false_alarms": {
            "reviewed_clean_rows": reviewed_clean_rows,
            "flagged_clean_rows": flagged_clean_rows,
            "rate": (
                flagged_clean_rows / reviewed_clean_rows
                if reviewed_clean_rows else None
            ),
        },
    }