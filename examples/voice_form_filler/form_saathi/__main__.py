"""Command line: the whole pipeline without the UI.

    python -m form_saathi detect sample_data/bank_account_form_en.png
    python -m form_saathi fill   sample_data/bank_account_form_en.png answers.json
    python -m form_saathi demo   bank_account_form_en --lang ta     # simulated voice interview

`demo` plays the user with indic-speak: each demo answer in sample_data/<form>.truth.json is spoken in
--lang, then goes through exactly what the app does with a microphone recording (indic-transcribe ->
normalise -> script policy), the confirmation is answered "yes", and the filled form, a PDF and the
spoken read-back are written to outputs/.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config
from .bodhan_client import BodhanClient, BodhanError
from .dialogue import Interview
from .field_detect import detect_fields
from .ingest import load_path, prepare
from .models import Box
from .render import overlay, render, to_pdf


def _detect(path: Path, client: BodhanClient):
    page, info = prepare(load_path(path)[0])
    schema = detect_fields(page, client)
    print(f"{path.name}: language={schema.form_language} deskew={info['deskew_degrees']}° ocr={schema.ocr_attempt}")
    for f in schema.fields:
        where = f"{len(f.options)} options" if f.options else f"{len(f.regions)} {f.region_type}"
        print(f"  {f.id:36} {f.kind:12} {where:12} {f.label!r}" + (f"  ({f.label_en})" if f.label_en != f.label else ""))
    return page, schema


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="form_saathi")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("detect")
    d.add_argument("image", type=Path)
    f = sub.add_parser("fill")
    f.add_argument("image", type=Path)
    f.add_argument("answers", type=Path, help="JSON object {field_id: value}")
    m = sub.add_parser("demo")
    m.add_argument("form", help="a sample name in sample_data/, e.g. bank_account_form_en")
    m.add_argument("--lang", default="ta", choices=sorted(config.LANGUAGES))
    m.add_argument("--photo", action="store_true", help="use the phone-photo variant of the sample")
    args = ap.parse_args(argv)

    client = BodhanClient()
    config.OUTPUTS.mkdir(exist_ok=True)

    if args.cmd == "detect":
        page, schema = _detect(args.image, client)
        out = config.OUTPUTS / f"{args.image.stem}_fields.png"
        overlay(page, schema).save(out)
        (config.OUTPUTS / f"{args.image.stem}_schema.json").write_text(
            json.dumps(schema.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"wrote {out}")
        return 0

    if args.cmd == "fill":
        page, schema = _detect(args.image, client)
        answers = json.loads(args.answers.read_text(encoding="utf-8"))
        out = config.OUTPUTS / f"{args.image.stem}_filled.png"
        render(page, schema, answers).save(out)
        print(f"wrote {out}")
        return 0

    # demo: a simulated voice interview
    from .samples import ensure

    ensure(args.form)
    image = config.SAMPLE_DATA / (f"{args.form}.photo.jpg" if args.photo else f"{args.form}.png")
    truth = json.loads((config.SAMPLE_DATA / f"{args.form}.truth.json").read_text(encoding="utf-8"))
    page, schema = _detect(image, client)
    # match the sample's demo answers to detected fields by where their labels sit on the page
    by_field = {}
    for f in schema.fields:
        fb = Box.of(f.label_bbox)
        best = max(truth["fields"], key=lambda t: Box.of(t["label_bbox"]).iou(fb))
        if Box.of(best["label_bbox"]).iou(fb) > 0.3:
            by_field[f.id] = truth["answers"].get(best["id"], {})
    voice = config.VOICES[args.lang][0]
    iv = Interview(schema, args.lang, voice, client)
    print(f"\nInterview in {config.LANGUAGES[args.lang]} (voice {voice}):")
    while not iv.done:
        fld = iv.current
        spoken = by_field.get(fld.id, {}).get("spoken", {}).get(args.lang)
        try:
            q_native, q_en = iv.question(fld)
        except BodhanError as e:
            print(f"  - {fld.id}: {e}; skipped")
            iv.skip(fld)
            iv.next()
            continue
        if not spoken:
            print(f"  - {fld.id}: no demo answer in {args.lang}; skipped")
            iv.skip(fld)
            iv.next()
            continue
        client.speak(q_native, voice, args.lang)  # what the app would play
        a = None
        for speaker in (config.VOICES[args.lang][-1], config.VOICES[args.lang][0]):  # second try: another voice
            try:
                person = client.speak(spoken, speaker, args.lang, style=None)
                a = iv.hear(fld, person)
            except BodhanError as e:
                print(f"    ({e} -> asking again)")
                continue
            if not a.problem:
                break
            print(f"    (heard {a.heard[:40]!r}: {a.problem} -> asking again)")
        if a is None:
            iv.skip(fld)
            iv.next()
            continue
        print(f"  Q {q_native}\n    ({q_en})\n    heard {a.heard!r} -> writes {a.value!r}" + (f"  [{a.problem}]" if a.problem else ""))
        iv.confirm(fld, ok=not a.problem)
        iv.next()
    filled = render(page, schema, iv.values())
    stem = f"{args.form}_{args.lang}"
    filled.save(config.OUTPUTS / f"{stem}_filled.png")
    (config.OUTPUTS / f"{stem}_filled.pdf").write_bytes(to_pdf(filled))
    (config.OUTPUTS / f"{stem}_readback.wav").write_bytes(iv.readback_audio())
    print("\nRead-back:\n  " + "\n  ".join(iv.readback_sentences()))
    print(f"\nwrote outputs/{stem}_filled.png, .pdf and _readback.wav")
    return 0


if __name__ == "__main__":
    sys.exit(main())
