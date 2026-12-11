# What this file does, in plain English
#
# This file creates a 128x128 square face avatar (`portraits/<speaker>.jpg` and `portraits/index.json`) for each
# speaker right after diarization, using the visual face tracks and Light-ASD active-speaker scores in `faces.json`
# (from `lipsync/faces.py`) together with the final speaker turns in `diarization.json`.
#
# Why: labels like "Speaker 1" and "Speaker 2" are hard for a user to tell apart. Showing the face of the person who
# actually spoke makes it effortless to verify diarization, assign voices, or reassign lines. Speakers who never
# clearly appear talking on camera (such as an off-screen narrator or voice-over) get no portrait rather than risking
# a wrong face.
#
# How the functions work and why:
# - `_smooth` and `_clear_pieces`: `_smooth` applies a 5-frame moving average to each track's Light-ASD scores (matching
#   `prepass.smooth`). `_clear_pieces` slices every diarization turn at shot boundaries and finds pieces at least
#   `CLEAR_MIN_S` (1.0 s) long where one eligible face track overlaps at least 25% of the piece, has a positive mean
#   speaking score, leads the runner-up face by at least `CLEAR_LEAD` (1.0), and has at least `CLEAR_POSITIVE` (60%)
#   of its frames scoring above 0.
# - `match`: Sums the duration of clear pieces for each `(speaker, person)` pair and greedily assigns each speaker
#   the `person` with the most clear speaking seconds (requiring at least `VOTE_MIN_S = 2.0 s`), enforcing a one-to-one
#   mapping (`taken`) so two speakers are never given the same person's face.
# - `_frames`, `_grab_crop`, `_sharpness`, and `_save_jpg`: Once a speaker is matched to a person's clear pieces,
#   `_frames` collects up to `CANDIDATES` (6) candidate `(track, frame)` pairs—picking the midpoint frame and the
#   largest-bbox frame from each piece, sorted largest-face-first. For each candidate, `_grab_crop` uses `ffmpeg` to
#   extract the frame, crop a square around the face box (padded by `PAD = 1.7` for hair and chin and shifted slightly
#   upward by `LIFT = 0.06` so the eyes and forehead are centered), and resize it to `SIZE` (128 px) with Lanczos
#   resampling as raw RGB24 bytes. `_sharpness` computes the variance of the discrete Laplacian on the luminance so
#   blurry or motion-smeared frames are rejected in favor of the sharpest frame, and `_save_jpg` encodes the winner to
#   JPEG via `ffmpeg`.
# - `build`, `clear`, `load`, `path`, and `main`: `build` writes all crops and `index.json` into a temporary
#   `portraits.tmp` directory and atomically renames it to `portraits` (recording `"error"` in `index.json` instead
#   of raising if anything fails, so portrait generation never breaks diarization). `load` returns `{speaker: mtime}`
#   so `studio._speakers` can append `?v=<mtime>` cache-busting query strings, `path` resolves `<speaker>.jpg` for
#   `GET /v2/runs/{id}/speakers/{n}/face`, `clear` removes the folder, and `main` is a CLI entry point
#   (`python -m backend.portraits`) to backfill portraits for existing runs in `storage/`.

"""Speaker portraits: a small square face crop per speaker, for the UI.

Made right after diarization from faces.json (lipsync/faces.py: shots, face tracks, people, Light-ASD scores) and
the run's final turns (diarization.json, after the face fixes, if any). A speaker gets the person whose face is
clearly speaking in their turns for the most seconds, the test faces.py uses for its fixes; no two speakers get
the same person. A speaker never clearly seen talking (a voice-over, a narrator) gets no portrait.
The crop is the sharpest of a few frames where that person is talking, read by ffmpeg.

Writes <run dir>/portraits/: <speaker>.jpg and index.json ({speaker: {person, seconds, frame}}, or {"error"}).

Old runs: python -m backend.portraits [run id ...] (default: every run in storage/). A run without faces.json
first gets one (lipsync/run.sh faces, needs a free GPU); its turns are left as they are.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

DIR = "portraits"
SIZE = 128  # px, square
PAD = 1.7  # crop side / face box side: room for hair and chin
LIFT = 0.06  # the crop's centre sits this share of its side above the face box's
CLEAR_MIN_S = 1.0  # faces.py FIX_MIN_S: shorter pieces never count as clear
CLEAR_LEAD = 1.0  # faces.py FIX_MARGIN: the face's mean score leads the next eligible face's (or 0) by this
CLEAR_POSITIVE = 0.6  # faces.py FIX_POSITIVE: share of its frames in the piece scoring above 0
VOTE_MIN_S = 2.0  # s of clear pieces a person needs to be a speaker's portrait
CANDIDATES = 6  # frames tried per portrait


def _smooth(scores):
    return np.convolve(np.pad(scores, 2, mode="edge"), np.ones(5) / 5, mode="valid")  # prepass.smooth


def _clear_pieces(turns, faces):
    """(speaker, person, track, a, b) for every piece (a turn cut at shot cuts, frames a..b-1) with a face
    clearly speaking in it."""
    fps, tracks = faces["fps"], faces["tracks"]
    out = []
    for turn in turns:
        a, b = int(round(turn["start"] * fps)), int(round(turn["end"] * fps))
        for s, (sa, sb) in enumerate(faces["shots"]):
            pa, pb = max(a, sa), min(b, sb)
            if (pb - pa) / fps < CLEAR_MIN_S:
                continue
            cands = []
            for t in tracks:
                oa, ob = max(pa, t["f0"]), min(pb, t["f1"] + 1)
                if t["shot"] != s or not t["eligible"] or ob - oa < 0.25 * (pb - pa):
                    continue
                sc = t["smooth"][oa - t["f0"] : ob - t["f0"]]
                cands.append((float(sc.mean()), float((sc > 0).mean()), t, oa, ob))
            cands.sort(key=lambda c: -c[0])
            if not cands:
                continue
            score, positive, t, oa, ob = cands[0]
            lead = score - (cands[1][0] if len(cands) > 1 else 0.0)
            if score > 0 and lead >= CLEAR_LEAD and positive >= CLEAR_POSITIVE:
                out.append((turn["speaker"], t["person"], t, oa, ob))
    return out


def match(turns, faces):
    """{speaker: (person, seconds, pieces)}: each speaker's person, most clear seconds first, one speaker each."""
    for t in faces["tracks"]:
        t["smooth"] = _smooth(np.array(t["scores"], float))
    pieces = _clear_pieces(turns, faces)
    secs = {}
    for spk, person, _, a, b in pieces:
        secs[(spk, person)] = secs.get((spk, person), 0.0) + (b - a) / faces["fps"]
    out, taken = {}, set()
    for (spk, person), s in sorted(secs.items(), key=lambda x: -x[1]):
        if s >= VOTE_MIN_S and spk not in out and person not in taken:
            out[spk] = (person, s, [p for p in pieces if p[0] == spk and p[1] == person])
            taken.add(person)
    return out


def _frames(pieces):
    """Candidate (track, frame) pairs: per piece its middle frame and its biggest face, biggest faces first."""
    cands = set()
    for _, _, t, a, b in pieces:
        heights = np.array([box[3] - box[1] for box in t["boxes"][a - t["f0"] : b - t["f0"]]])
        cands.add((t["id"], (a + b) // 2))
        cands.add((t["id"], a + int(heights.argmax())))
    tracks = {p[2]["id"]: p[2] for p in pieces}

    def height(c):
        box = tracks[c[0]]["boxes"][c[1] - tracks[c[0]]["f0"]]
        return box[3] - box[1]

    return [(tracks[tid], f) for tid, f in sorted(cands, key=height, reverse=True)[:CANDIDATES]]


def _grab_crop(video, t_s, box, ffmpeg_bin):
    """Grab one frame at t_s, crop a square around box (padded, lifted, kept inside frame) and scale to SIZE px."""
    x1, y1, x2, y2 = box
    raw_side = PAD * max(x2 - x1, y2 - y1)
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    side = f"min({raw_side:.3f},min(iw,ih))"
    vf = (
        f"crop=w='{side}':h='{side}'"
        f":x='clip({cx:.3f}-out_w/2,0,iw-out_w)'"
        f":y='clip({cy:.3f}-{LIFT}*out_h-out_h/2,0,ih-out_h)',"
        f"scale={SIZE}:{SIZE}:flags=lanczos"
    )
    p = subprocess.run(
        [ffmpeg_bin, "-v", "error", "-ss", f"{t_s:.3f}", "-i", str(video), "-frames:v", "1",
         "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True,
    )
    expected = SIZE * SIZE * 3
    if p.returncode or len(p.stdout) != expected:
        raise RuntimeError(f"ffmpeg couldn't read the frame at {t_s:.2f} s: {p.stderr.decode()[-300:]}")
    return np.frombuffer(p.stdout, dtype=np.uint8).reshape(SIZE, SIZE, 3)


def _sharpness(rgb):
    g = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    lap = 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def _save_jpg(rgb, out_path, ffmpeg_bin):
    p = subprocess.run(
        [ffmpeg_bin, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{SIZE}x{SIZE}", "-i", "-", "-frames:v", "1", "-q:v", "3", str(out_path)],
        input=rgb.tobytes(),
        capture_output=True,
    )
    if p.returncode or not out_path.is_file():
        raise RuntimeError(f"ffmpeg couldn't write {out_path.name}: {p.stderr.decode()[-300:]}")


def build(jdir: Path, video: Path, ffmpeg_bin: str) -> dict:
    """Make <run dir>/portraits/ from faces.json and diarization.json's turns, replacing any earlier one.
    Returns the index. Never raises: a failure is recorded as the index's "error" (and no portraits)."""
    tmp = jdir / f"{DIR}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        faces = json.loads((jdir / "faces.json").read_text())
        turns = json.loads((jdir / "diarization.json").read_text())["turns"]
        index = {}
        for spk, (person, secs, pieces) in sorted(match(turns, faces).items()):
            best = None
            for t, f in _frames(pieces):
                crop = _grab_crop(video, f / faces["fps"], t["boxes"][f - t["f0"]], ffmpeg_bin)
                sharp = _sharpness(crop)
                if best is None or sharp > best[0]:
                    best = (sharp, crop, f)
            _save_jpg(best[1], tmp / f"{spk}.jpg", ffmpeg_bin)
            index[str(spk)] = {"person": person, "seconds": round(secs, 2), "frame": best[2]}
    except Exception as exc:
        shutil.rmtree(tmp)
        tmp.mkdir()
        index = {"error": f"{type(exc).__name__}: {exc}"}
    (tmp / "index.json").write_text(json.dumps(index, indent=2))
    shutil.rmtree(jdir / DIR, ignore_errors=True)
    tmp.rename(jdir / DIR)
    return index


def clear(jdir: Path):
    shutil.rmtree(jdir / DIR, ignore_errors=True)


def load(jdir: Path) -> dict:
    """{speaker: version} of the speakers with a portrait; the version (the file's mtime) changes when it is
    remade, for the browser's cache. {} for runs without portraits."""
    out = {}
    for path in (jdir / DIR).glob("*.jpg"):
        if path.stem.isdigit():
            out[int(path.stem)] = int(path.stat().st_mtime)
    return out


def path(jdir: Path, speaker: int) -> Path | None:
    p = jdir / DIR / f"{speaker}.jpg"
    return p if p.is_file() else None


def main():
    root = Path(__file__).resolve().parent.parent
    storage = root / "storage"
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
    except ImportError:
        sys.exit("needs imageio_ffmpeg (the app's venv)")
    ffmpeg_bin = get_ffmpeg_exe()
    runs = [storage / r for r in sys.argv[1:]] or sorted(p for p in storage.iterdir() if (p / "run.json").is_file())
    for jdir in runs:
        info = json.loads((jdir / "run.json").read_text())
        if not (jdir / "diarization.json").is_file() or not info.get("video"):
            print(f"{jdir.name}: not diarized, skipped")
            continue
        video = jdir / info["video"]
        if not (jdir / "faces.json").is_file():
            print(f"{jdir.name}: no faces.json, running lipsync/run.sh faces ...", flush=True)
            with open(jdir / "faces.log", "a") as log:
                code = subprocess.run([str(root / "lipsync/run.sh"), "faces", str(jdir), video.name],
                                      stdout=log, stderr=subprocess.STDOUT).returncode
            if code or not (jdir / "faces.json").is_file():
                print(f"{jdir.name}: faces failed (exit {code}, see faces.log), skipped")
                continue
        index = build(jdir, video, ffmpeg_bin)
        print(f"{jdir.name}: {index}")


if __name__ == "__main__":
    main()
