"""Stage 5: paper.json (+ audio.json) -> one self-contained, offline player.html next to the audio.

    python player.py outputs/SocialScience-SQP_hi

The page plays audio/qNN.wav from its own folder, so the whole folder can be copied to a pen drive.
"""

import html
import json
import re
import sys
from pathlib import Path

import voice

TEMPLATE = Path(__file__).parent / "player" / "template.html"
DURATION = re.compile(r"(\d)\s*(?:Hours|hours|घंटे)")
COMPENSATORY_MIN_PER_HOUR = 20  # CBSE: 20 minutes per hour for candidates with disabilities (60 min for 3 hours)


def player_data(paper_dir: Path) -> dict:
    paper = json.loads((paper_dir / "paper.json").read_text(encoding="utf-8"))
    manifest = paper_dir / "audio.json"
    audio = json.loads(manifest.read_text(encoding="utf-8"))["questions"] if manifest.exists() else []
    files = {(a["number"], a["vi"]): a for a in audio}
    no_file = {"file": None, "cues": []}
    lang = paper["lang"]

    hours = DURATION.search(" ".join(paper["instructions"]))
    hours = int(hours.group(1)) if hours else 3
    questions = []
    for si, s in enumerate(paper["sections"]):
        for q in s["questions"]:
            n = q["number"]
            questions.append({
                "number": n, "section": si, "marks": q["marks"], "lines": q["lines"], "options": q["options"],
                "vi_lines": q["vi_lines"], "vi_replaces": q["vi_replaces"],
                "audio": files.get((n, False), no_file)["file"], "vi_audio": files.get((n, True), no_file)["file"],
                # [start seconds, first line, last line] per sentence: captions, "repeat sentence", one option again
                "cues": files.get((n, False), no_file).get("cues", []), "vi_cues": files.get((n, True), no_file).get("cues", []),
            })
    title = next((x.strip("* ") for x in paper["instructions"] if not x.isdigit()), paper_dir.name)
    return {
        "id": paper_dir.name, "lang": lang, "title": title,
        "voice": voice.commands(lang, max(q["number"] for q in questions)), "voiceModel": f"../voice/{voice.MODEL[lang]}.tar.gz",
        "minutes": hours * 60 + hours * COMPENSATORY_MIN_PER_HOUR,
        "sections": [{"name": s["name"], "title": s.get("title", "")} for s in paper["sections"]],
        "questions": questions,
    }


def build(paper_dir: Path) -> Path:
    data = player_data(paper_dir)
    # "</" would end the <script> element early.
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    page = TEMPLATE.read_text(encoding="utf-8")
    for key, value in (("__LANG__", data["lang"]), ("__TITLE__", html.escape(data["title"])), ("__PAPER_DATA__", blob)):
        page = page.replace(key, value)
    dest = paper_dir / "player.html"
    dest.write_text(page, encoding="utf-8")
    return dest


if __name__ == "__main__":
    paper_dir = Path(sys.argv[1])
    dest = build(paper_dir)
    data = player_data(paper_dir)
    with_audio = sum(bool(q["audio"]) for q in data["questions"])
    print(f"{dest}: {len(data['questions'])} questions, {with_audio} with audio, timer {data['minutes']} min")
