# What this file does, in plain English
#
# This file measures audio-visual lip-sync confidence using SyncNet (`checkpoints/auxiliary/syncnet_v2.model` from
# the LatentSync repository). `lipsync/worker.py` imports `load_scorer` and `unsynced` as a quality gate on every
# generated lip-sync clip, and the file can also be run standalone (`lipsync/run.sh syncscore <run dir>`) to re-score
# all clips of a finished run into `lipsync/syncscore.json`.
#
# Why: generative lip-sync models occasionally produce blurry mouths, fail to track an extreme head turn, or hallucinate
# lip motion during silence. By scoring both the newly synced crop and the original unsynced crop paired with the
# exact same dubbed audio, `worker.py` only keeps a clip when its SyncNet confidence is at least `KEEP_MIN` (3.0) and
# beats the unsynced crop by at least `KEEP_GAIN` (1.5).
#
# How the functions work and why:
# - `load_scorer(work)`: Symlinks LatentSync's `checkpoints`, `eval`, and `latentsync` directories into `work`, loads
#   `SyncNetEval` (`syncnet_v2.model`) and `SyncNetDetector` (S3FD face detector) on CUDA, and returns a `score(video)`
#   closure. When `score(video)` is called, it runs `detector` with `min_track=MIN_TRACK` (25 frames = 1 s at 25 fps,
#   lowered from LatentSync's stock 50 frames so speaking ranges between 1 s and 2 s aren't left unscored) and
#   returns the mean SyncNet confidence across detected face crops (or `None` if no track of >= 25 frames is found).
# - `unsynced(clip_dir, rid, out)`: Muxes the original unsynced face crop `<rid>_in.mp4` with the dubbed audio clip
#   `<rid>.wav` via `ffmpeg` to produce the baseline reference video that the LatentSync clip must beat.
# - `main()`: Standalone CLI entry point that iterates over `lipsync/clips.json`, scores both `clips/<id>.mp4`
#   (`synced`) and `unsynced(...)` (`unsynced`) via `load_scorer`, prints each result, and saves `lipsync/syncscore.json`.

"""SyncNet lip-sync confidence (LatentSync's eval/eval_sync_conf.py): the worker's keep-or-drop check, and a
standalone re-scorer for tests.

Standalone, with the LatentSync venv, through run.sh (RAM cap, free GPU):
    lipsync/run.sh syncscore <run dir>
re-scores each synced clip of lipsync/clips.json and the same crop unsynced with the same dub audio, and
writes lipsync/syncscore.json. Higher is better.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from statistics import fmean

from prepass import FFMPEG, LATENTSYNC

REPO = LATENTSYNC / "LatentSync"
MIN_TRACK = 25  # frames: shortest face track SyncNet scores (the stock 50 would leave ranges under 2 s unscored)


def load_scorer(work):
    """SyncNet and its S3FD face detector, working in `work` (they write ./detect_results and ./temp).
    Returns score(video) -> confidence, or None if no face track of MIN_TRACK frames is found."""
    for name in ("checkpoints", "eval", "latentsync"):
        if not (work / name).exists():
            (work / name).symlink_to(REPO / name)
    os.chdir(work)
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from eval.syncnet import SyncNetEval
    from eval.syncnet_detect import SyncNetDetector

    syncnet = SyncNetEval(device="cuda")
    syncnet.loadParameters("checkpoints/auxiliary/syncnet_v2.model")
    detector = SyncNetDetector(device="cuda", detect_results_dir="detect_results")

    def score(video):
        shutil.rmtree("detect_results", ignore_errors=True)
        detector(video_path=str(video), min_track=MIN_TRACK)
        crops = sorted(os.listdir("detect_results/crop"))
        if not crops:
            return None
        return round(fmean(syncnet.evaluate(video_path=f"detect_results/crop/{c}", temp_dir="temp")[2] for c in crops), 2)

    return score


def unsynced(clip_dir, rid, out):
    """The range's crop as it was, with the dub audio: the reference the synced clip must beat."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(clip_dir / f"{rid}_in.mp4"), "-i", str(clip_dir / f"{rid}.wav"),
                    "-c:v", "copy", "-c:a", "aac", "-shortest", str(out)], check=True)
    return out


def main():
    run = Path(sys.argv[1]).resolve()
    ls_dir = run / "lipsync"
    clips = json.loads((ls_dir / "clips.json").read_text())["clips"]
    work = ls_dir / "work_sync"
    work.mkdir(exist_ok=True)
    score = load_scorer(work)
    out = []
    for c in clips:
        if not (ls_dir / "clips" / f"{c['id']}.mp4").exists():
            continue
        ref = unsynced(ls_dir / "clips", c["id"], work / f"ref_{c['id']}.mp4")
        rec = {"id": c["id"], "seconds": round(c["end"] - c["start"], 2),
               "synced": score(ls_dir / "clips" / f"{c['id']}.mp4"), "unsynced": score(ref)}
        out.append(rec)
        print("SCORE " + json.dumps(rec), flush=True)
    (ls_dir / "syncscore.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
