import argparse
import json
import unicodedata
from pathlib import Path

from .calibration import read_jsonl
from .formatting import FENCE_LINE, check_markdown_fences
from .numbers import numbers_in


def inject_number_error(row: dict) -> dict | None:
    source = row.get("source")
    translation = row.get("translation")
    if not isinstance(source, str) or not isinstance(translation, str):
        return None

    source_numbers = {value for value, _ in numbers_in(source)}
    for value, match in numbers_in(translation):
        if value not in source_numbers:
            continue

        original = match.group()
        digit = unicodedata.decimal(original[-1])
        digit_zero = ord(original[-1]) - digit
        replacement = original[:-1] + chr(digit_zero + (digit + 1) % 10)
        start, end = match.span()

        return {
            **row,
            "id": f"{row['id']}-injected-number",
            "translation": translation[:start] + replacement + translation[end:],
            "labels": [{
                "type": "number",
                "severity": "major",
                "field": "translation",
                "span": [start, start + len(replacement)],
            }],
            "label_origin": "injected",
        }

    return None


def inject_format_error(row: dict) -> dict | None:
    translation = row.get("translation")
    if not isinstance(translation, str) or check_markdown_fences(translation):
        return None

    fences = list(FENCE_LINE.finditer(translation))
    if len(fences) < 2:
        return None

    closing = fences[-1]
    if closing.group(2).strip():
        return None

    mutated = translation[:closing.start()] + translation[closing.end():]
    findings = check_markdown_fences(mutated)
    if len(findings) != 1:
        return None

    return {
        **row,
        "id": f"{row['id']}-injected-format",
        "translation": mutated,
        "labels": [{
            "type": "format",
            "severity": "major",
            "field": "translation",
            "span": findings[0]["span"],
        }],
        "label_origin": "injected",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject labeled number errors.")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--kind", choices=("number", "format"), default="number")
    args = parser.parse_args()

    if args.input.resolve() == args.output.resolve():
        parser.error("--input and --output must be different files.")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with args.output.open("w", encoding="utf-8") as output:
        for row in read_jsonl(args.input):
            if args.kind == "format":
                mutated = inject_format_error(row)
            else:
                mutated = inject_number_error(row)
            if mutated is not None:
                output.write(json.dumps(mutated, ensure_ascii=False) + "\n")
                written += 1

    print(f"Wrote {written} labeled example(s).")


if __name__ == "__main__":
    main()