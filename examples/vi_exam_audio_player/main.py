"""One command from a CBSE sample-paper PDF to an offline audio player.

    python main.py fetch                                   # download the sample papers into sample_data/
    python main.py build sample_data/SocialScience-SQP_hi.pdf [more.pdf …]
    python main.py build sample_data/Science-SQP.pdf --no-audio   # text-only player, no speech credit used
    python main.py bundle                                  # every voiced paper -> outputs/exam_bundle/ (offline)

Writes outputs/<paper>/: paper.json, speakable.json, audio/, player.html and report.md.
The bundle is a folder to copy to exam laptops: index.html lists the papers; nothing in it needs the internet.
Double-click start.command (Mac, Linux) or start.bat (Windows) to open it on http://127.0.0.1:8765, which voice
commands need (python voice.py fetch first); opened straight from disk, everything else still works.
Every stage caches its API calls, so re-running a paper only pays for what changed.
"""

import argparse
import html
import json
import shutil
import sys
from pathlib import Path

import fetch_papers
import player
import structure
import tts
import verbalise
import voice


def report(out: Path, paper: structure.Paper, failures: list[str], spoken: dict, audio: dict | None) -> Path:
    qs = paper.questions()
    lines = [
        f"# {out.name}", "",
        f"- Source: {paper.source}",
        f"- Sections: {len(paper.sections)}; questions: {len(qs)} (paper states {paper.stated_questions})",
        f"- Marks found: {sum(q.marks or 0 for q in qs)} (paper states {paper.stated_marks})",
        f"- Questions with a VI alternative: {', '.join(str(q.number) for q in qs if q.vi_lines) or 'none'}",
        "", "## Self-consistency checks", "",
        *([f"- {f}" for f in failures] or ["All passed: question numbers, question count, marks total and section totals."]),
        "", "## Parser notes", "", *([f"- {p}" for p in paper.problems] or ["None."]),
        "", "## Unreadable text", "", *([f"- {p}" for p in spoken["problems"]] or ["None: every line has a spoken form."]),
    ]
    if audio:
        minutes = sum(q["seconds"] for q in audio["questions"]) / 60
        lines += ["", "## Audio", "",
                  f"- {len(audio['questions'])} files, {minutes:.1f} minutes, voice {audio['voice']}",
                  f"- Characters sent to indic-speak in this run: {audio['chars_sent']} (cached clips are free)",
                  *[f"- Clip reached 30 s and may be cut: {t[:80]}" for t in audio["possibly_cut"]]]
    lines += ["", "Open `player.html` and press Space to start; H lists the keys.", ""]
    dest = out / "report.md"
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest


def build(pdf: Path, with_audio: bool = True) -> Path:
    print(f"== {pdf.name}")
    paper, failures, out = structure.build(pdf)
    print(f"   structure: {len(paper.questions())} questions from {paper.source}; {len(failures)} check failures")
    spoken = verbalise.build(out)
    print(f"   verbalise: {len(spoken['problems'])} unreadable fragments")
    audio = tts.build(out) if with_audio else None
    player.build(out)
    dest = report(out, paper, failures, spoken, audio)
    print(f"   -> {out / 'player.html'}\n   -> {dest}")
    return out


OUTPUTS = Path(__file__).parent / "outputs"
INDEX = """<!doctype html>
<html lang="hi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>परीक्षा पत्र · Exam papers</title>
<style>
  :root { --bg: #ffffff; --fg: #111111; --muted: #4a4a4a; --focus: #ffbf00; }
  @media (prefers-color-scheme: dark) { :root { --bg: #111111; --fg: #f5f5f5; --muted: #c8c8c8; } }
  body { margin: 0; background: var(--bg); color: var(--fg); font: 1.25rem/1.6 system-ui, "Noto Sans Devanagari", sans-serif; }
  main { max-width: 48rem; margin: 0 auto; padding: 1rem; }
  li { margin: .75rem 0; }
  a { color: var(--fg); font-weight: 700; }
  a:focus-visible { outline: 4px solid var(--focus); outline-offset: 2px; }
  .muted { color: var(--muted); }
</style>
</head>
<body>
<main>
<h1>परीक्षा पत्र · <span lang="en">Exam papers</span></h1>
<p>पत्र चुनने के लिए Tab दबाएँ, फिर Enter। <span lang="en">Press Tab to choose a paper, then Enter.</span></p>
<ul>
__ITEMS__
</ul>
</main>
<script>document.querySelector("a")?.focus();</script>
</body>
</html>
"""
PORT = 8765  # fixed, so Chrome remembers the microphone permission for the bundle
START = {
    "start.command": f"""#!/bin/sh
# Serves this folder on this computer only and opens the paper list. Close this window to stop.
cd "$(dirname "$0")"
(sleep 1 && (open "http://127.0.0.1:{PORT}/" 2>/dev/null || xdg-open "http://127.0.0.1:{PORT}/")) &
exec python3 -m http.server {PORT} --bind 127.0.0.1
""",
    "start.bat": f"""@echo off
rem Serves this folder on this computer only and opens the paper list. Close this window to stop.
cd /d "%~dp0"
start "" "http://127.0.0.1:{PORT}/"
python -m http.server {PORT} --bind 127.0.0.1
""",
}
ABOUT = {"hi": "हिंदी, {n} प्रश्न, {m} मिनट ऑडियो", "en": "English, {n} questions, {m} minutes of audio"}


def bundle(dest: Path) -> Path:
    """Copy every voiced paper's player and audio into one offline folder with an index page."""
    items = []
    for d in sorted(x for x in OUTPUTS.iterdir() if (x / "audio.json").exists() and (x / "player.html").exists()):
        data = player.player_data(d)
        minutes = round(sum(q["seconds"] for q in json.loads((d / "audio.json").read_text(encoding="utf-8"))["questions"]) / 60)
        shutil.copytree(d / "audio", dest / d.name / "audio", dirs_exist_ok=True)
        shutil.copy2(d / "player.html", dest / d.name / "player.html")
        about = ABOUT[data["lang"]].format(n=len(data["questions"]), m=minutes)
        items.append(f'<li lang="{data["lang"]}"><a href="{html.escape(d.name)}/player.html">{html.escape(data["title"])}</a>'
                     f' <span class="muted">({d.name}) {about}</span></li>')
        print(f"   {d.name}: {about}")
    if not items:
        raise SystemExit("No voiced papers in outputs/. Run: python main.py build <paper.pdf>")
    (dest / "index.html").write_text(INDEX.replace("__ITEMS__", "\n".join(items)), encoding="utf-8")
    for name, script in START.items():
        (dest / name).write_text(script, encoding="utf-8", newline="\r\n" if name.endswith(".bat") else "\n")
        (dest / name).chmod(0o755)
    if (voice.VOICE_DIR / "vosk.js").exists():
        shutil.copytree(voice.VOICE_DIR, dest / "voice", dirs_exist_ok=True)
    else:
        print("   voice commands off: run `python voice.py fetch`, then bundle again")
    print(f"-> {dest / 'index.html'}")
    return dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", help="download the sample papers")
    b = sub.add_parser("build", help="PDF -> player")
    b.add_argument("pdf", nargs="+", type=Path)
    b.add_argument("--no-audio", action="store_true", help="skip speech: a text-only player, no speech credit")
    k = sub.add_parser("bundle", help="voiced papers -> one offline folder for exam laptops")
    k.add_argument("--out", type=Path, default=OUTPUTS / "exam_bundle")
    args = ap.parse_args(argv)
    if args.command == "fetch":
        return fetch_papers.main()
    if args.command == "bundle":
        bundle(args.out)
        return 0
    for pdf in args.pdf:
        if "-MS" in pdf.stem:  # `build sample_data/*.pdf` would otherwise voice the marking schemes (eval only)
            print(f"== {pdf.name}: marking scheme, skipped (used by eval/run_eval.py only)")
            continue
        build(pdf, with_audio=not args.no_audio)
    return 0


if __name__ == "__main__":
    sys.exit(main())
