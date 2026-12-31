"""Build the injected demo dataset from clean reference rows. Deterministic for a given seed.

    python scripts/build_injected_demo.py --input data/labels_self.jsonl --out data/demo.jsonl

Per language, rows with no label are the clean pool. Each pool row becomes a clean copy and a
corrupted copy (a programmatic Indic error from ``bodhan_eval.inject``, one category per row,
categories cycled). Rows that already carry a human label are kept as the labelled subset
(annotator ``self``). Indic text is only ever re-used from real translations; nothing is authored.
"""

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bodhan_eval.inject import build_dataset  # noqa: E402
from bodhan_eval.models import Item  # noqa: E402


def _row(item: Item, id_: str, labels: list[dict]) -> dict:
    return {"id": id_, "lang": item.lang, "source": item.source, "translation": item.translation,
            "labels": labels}


def build(rows: list[dict], seed: int) -> list[dict]:
    out: list[dict] = []
    by_lang: dict[str, list[Item]] = {}
    for row in sorted(rows, key=lambda r: (r["lang"], r["id"])):
        if row.get("labels"):
            out.append({**row, "id": f"self-{row['id']}"})
            continue
        by_lang.setdefault(row["lang"], []).append(
            Item(id=row["id"], lang=row["lang"], source=row["source"], translation=row["translation"])
        )
    for lang, pool in sorted(by_lang.items()):
        injected = build_dataset(pool, seed=seed + sum(map(ord, lang)), error_rate=1.0)
        for clean, bad in zip(pool, injected, strict=True):
            out.append(_row(clean, f"clean-{clean.id}", []))
            label = bad.labels[0]
            span = list(label.span) if label.span is not None else None
            out.append(_row(bad, f"inj-{label.type}-{clean.id}", [{
                "type": label.type, "severity": label.severity, "span": span,
                "annotator": "injector", "notes": label.extra.get("method", ""),
            }]))
    random.Random(seed).shuffle(out)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=20261119)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.input.read_text(encoding="utf-8").splitlines() if line.strip()]
    built = build(rows, args.seed)
    with args.out.open("w", encoding="utf-8", newline="\n") as handle:
        for row in built:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    print(f"wrote {len(built)} items to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
