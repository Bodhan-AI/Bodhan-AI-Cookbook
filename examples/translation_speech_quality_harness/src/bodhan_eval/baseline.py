from pathlib import Path

from .calibration import read_jsonl


def write_baseline_diff(baseline_dir: Path, output_dir: Path) -> None:
    def load_rows(path):
        return {(row["id"], row["lang"]): row for row in read_jsonl(path)}

    previous = load_rows(baseline_dir / "items.jsonl")
    current = load_rows(output_dir / "items.jsonl")

    new_flags = []
    cleared_flags = []
    changed_coverage = 0

    for item_id, lang in sorted(previous.keys() & current.keys()):
        old = previous[item_id, lang]
        new = current[item_id, lang]

        if set(old["checks_run"]) != set(new["checks_run"]):
            changed_coverage += 1
            continue

        old_categories = {flag["category"] for flag in old["flags"]}
        new_categories = {flag["category"] for flag in new["flags"]}

        for category in sorted(new_categories - old_categories):
            new_flags.append(f"- `{item_id}` ({lang}) — `{category}`")
        for category in sorted(old_categories - new_categories):
            cleared_flags.append(f"- `{item_id}` ({lang}) — `{category}`")

    lines = [
        "# Baseline comparison",
        "",
        f"- Present only in the current run: {len(current.keys() - previous.keys())}",
        f"- Present only in the baseline: {len(previous.keys() - current.keys())}",
        f"- Skipped because different checks ran: {changed_coverage}",
        "",
        "## New flag categories",
        "",
        *(new_flags or ["None."]),
        "",
        "## Cleared flag categories",
        "",
        *(cleared_flags or ["None."]),
    ]

    (output_dir / "diff.md").write_text("\n".join(lines) + "\n", encoding="utf-8")