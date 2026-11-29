"""Measure field detection against the synthetic ground truth (and, optionally, the voice loop).

    python tools/evaluate.py                 # detection on every sample_data/*.png and *.photo.jpg
    python tools/evaluate.py --loopback ta   # also: speak each demo answer in Tamil, transcribe, normalise

Detection metrics per form:
  recall     ground-truth fields found (a predicted label box overlaps the true one)
  precision  predicted fields that correspond to a real field
  kind       found fields whose kind (name/date/phone/...) is right
  placement  found fields whose answer would land in the right place (line/cell/comb cells/tick boxes)
OCR calls are cached in outputs/cache, so re-runs are free.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

RECIPE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RECIPE))

from form_saathi.bodhan_client import BodhanClient  # noqa: E402
from form_saathi.field_detect import detect_fields  # noqa: E402
from form_saathi.ingest import load_path, prepare  # noqa: E402
from form_saathi.models import Box, Field  # noqa: E402

SAMPLES = RECIPE / "sample_data"


def grow(b: list[int], px: int) -> Box:
    return Box(b[0] - px, b[1] - px, b[2] + px, b[3] + px)


def label_match(pred: Field, gt: dict) -> bool:
    p, g = Box.of(pred.label_bbox), Box.of(gt["label_bbox"])
    return p.iou(g) > 0.3 or (grow(gt["label_bbox"], 8).contains(p.cx, p.cy) and p.w > 0.4 * g.w)


def placement_ok(pred: Field, gt: dict, h: int) -> bool:
    if gt["region_type"] == "checkbox":
        if len(pred.options) != len(gt["options"]):
            return False
        return all(po.box and Box.of(po.box).iou(Box.of(go["box"])) > 0.4 for po, go in zip(pred.options, gt["options"], strict=False))
    if gt["region_type"] == "comb":
        return len(pred.regions) == len(gt["regions"]) and all(
            Box.of(p).iou(Box.of(g)) > 0.4 for p, g in zip(pred.regions, gt["regions"], strict=False))
    if gt["region_type"] == "box":
        return bool(pred.regions) and Box.of(pred.regions[0]).iou(Box.of(gt["regions"][0])) > 0.5
    # line / cell: the start of the answer must sit in the true region, and multi-line fields keep their lines
    if not pred.regions or len(pred.regions) < len(gt["regions"]):
        return False
    for p, g in zip(pred.regions, gt["regions"], strict=False):
        pb = Box.of(p)
        if not grow(g, h // 2).contains(pb.x1 + 10, pb.cy):
            return False
    return True


def evaluate(path: Path, client: BodhanClient, verbose: bool) -> dict:
    stem = path.name.split(".")[0]
    truth = json.loads((SAMPLES / f"{stem}.truth.json").read_text(encoding="utf-8"))
    page, info = prepare(load_path(path)[0])
    schema = detect_fields(page, client)
    gt_fields = truth["fields"]
    matched, kind_ok, place_ok, used = 0, 0, 0, set()
    rows = []
    for g in gt_fields:
        cand = [p for p in schema.fields if id(p) not in used and label_match(p, g)]
        if not cand:
            rows.append((g["id"], "MISSED", "", ""))
            continue
        p = cand[0]
        used.add(id(p))
        matched += 1
        k = p.kind == g["kind"]
        pl = placement_ok(p, g, schema.text_height)
        kind_ok += k
        place_ok += pl
        rows.append((g["id"], "ok", f"{p.kind}" + ("" if k else f" (want {g['kind']})"),
                     "ok" if pl else f"WRONG ({p.region_type}, {len(p.regions)} regions)"))
    extra = [p for p in schema.fields if id(p) not in used]
    n = len(gt_fields)
    res = {"form": path.name, "fields": n, "recall": matched / n, "precision": matched / max(1, len(schema.fields)),
           "kind": kind_ok / max(1, matched), "placement": place_ok / max(1, matched),
           "deskew": info["deskew_degrees"], "ocr": schema.ocr_attempt, "lang": schema.form_language}
    if verbose:
        print(f"\n## {path.name}  (lang={schema.form_language}, ocr={schema.ocr_attempt}, deskew={info['deskew_degrees']}°)")
        for r in rows:
            print(f"   {r[0]:34} {r[1]:7} {r[2]:28} {r[3]}")
        for p in extra:
            print(f"   EXTRA  {p.id!r} label={p.label!r} kind={p.kind}")
        for note in schema.ocr_notes:
            print(f"   note: {note[:160]}")
    return res


def loopback(lang: str, client: BodhanClient) -> None:
    """TTS -> STT -> normalise for every demo answer that has a spoken form in `lang`."""
    from form_saathi.config import VOICES
    from form_saathi.normalize import normalise_answer  # local import: only needed here

    print(f"\n# Voice loopback ({lang}): indic-speak -> indic-transcribe -> normalise")
    total = ok = 0
    for truth_path in sorted(SAMPLES.glob("*.truth.json")):
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        kinds = {f["id"]: f for f in truth["fields"]}
        for fid, ans in truth["answers"].items():
            spoken = ans["spoken"].get(lang)
            if not spoken or fid not in kinds:
                continue
            f = kinds[fid]
            try:
                wav = client.speak(spoken, VOICES[lang][-1], lang, style=None)  # a plain voice, like a person
                heard = client.transcribe(wav, lang)
            except Exception as e:  # noqa: BLE001 - report and keep measuring
                print(f"   ERR {truth['name'][:14]:14} {fid:26} {e}")
                continue
            time.sleep(2.0)  # stay under the per-minute limits
            value = normalise_answer(f["kind"], heard, lang, truth["form_language"], client,
                                     options=[o["text"] for o in f["options"]],
                                     uppercase="capital" in f["label"].lower())
            good = _same(value, ans["value"], f["kind"])
            total += 1
            ok += good
            print(f"   {'ok ' if good else 'BAD'} {truth['name'][:14]:14} {fid:26} said={spoken!r} heard={heard!r} -> {value!r}"
                  + ("" if good else f" (want {ans['value']!r})"))
    if total:
        print(f"   loopback accuracy: {ok}/{total} = {ok / total:.0%}")


def _same(got: str, want: str, kind: str) -> bool:
    import difflib
    import re

    if kind in ("date", "phone", "pincode", "number"):
        return re.sub(r"\D", "", got or "") == re.sub(r"\D", "", want)
    a, b = (got or "").lower().strip(), want.lower().strip()
    return a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--loopback", metavar="LANG")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()
    from form_saathi.samples import generate

    if not args.files and not list(SAMPLES.glob("*.truth.json")):
        generate()
    client = BodhanClient()
    files = args.files or sorted(list(SAMPLES.glob("*.png")) + list(SAMPLES.glob("*.photo.jpg")))
    results = [evaluate(f, client, not args.quiet) for f in files]
    print("\n| form | fields | recall | precision | kind | placement | OCR attempt | deskew |")
    print("|---|---|---|---|---|---|---|---|")
    for r in results:
        print(f"| {r['form']} | {r['fields']} | {r['recall']:.0%} | {r['precision']:.0%} | {r['kind']:.0%} | "
              f"{r['placement']:.0%} | {r['ocr']} | {r['deskew']}° |")
    if args.loopback:
        loopback(args.loopback, client)


if __name__ == "__main__":
    main()
