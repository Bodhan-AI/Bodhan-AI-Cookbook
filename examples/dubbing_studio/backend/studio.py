# What this file does, in plain English
#
# This is the orchestrator ("manager") of the entire dubbing pipeline (`APIRouter(prefix="/v2")`). Rather than doing
# heavy signal processing or model inference itself, it coordinates all the other modules in sequence, tracks live
# progress in memory, and persists every finished step to `storage/<run_id>/run.json` and `chunks.json` so runs can
# be reopened across server restarts and individual user edits only recompute what changed.
#
# How the functions work and why:
# - Configuration & concurrency (`configure`, `_set`, `_claim`, `_start`, `_run_dir`, `_now`):
#   `configure` receives the storage path, ffmpeg binary, and media helpers (`_trim`, `extract_audio`, `separate`)
#   from `main.py`. In-memory `runs[run_id]` records are never mutated in place: `_set` replaces the dict under
#   `_lock` and increments `version` so concurrent HTTP requests can safely serialize a snapshot while a background
#   thread moves on. `_claim` atomically checks that a run's status isn't in `RUNNING` before starting a new step
#   (returning 409 otherwise) so two jobs never clobber the same run. `_start` spawns a daemon thread for a pipeline
#   step and catches unhandled exceptions into `status="error"` and `failed_at`.
# - Persistence & state building (`_save_info`, `_read_info`, `_load`, `_record`, `_summary`, `_reached`, `_advance`,
#   `_mark_stale`, `_unstale`):
#   `_load` reads `run.json` and `chunks.json` from disk (running `_upgrade` for legacy formats) and populates `runs`
#   if needed. `_record` assembles the complete payload the UI polls (`GET /v2/runs/{id}`), combining metadata,
#   `_speakers`, `_segments`, progress counters (`_asr_done`, `_translate_done`, `_translate_total`, `_review_done`,
#   `_review_total`, `_tts_done`, `_tts_total`), and `_voices`. `_advance` moves `info["stage"]` forward along
#   `STAGES` (`diarized` -> `transcribed` -> `translated` -> `dubbed`) without regressing it when an earlier stage
#   is redone; instead, `_mark_stale` flags downstream stages (`translation`, `dub`, `lipsync`) as stale until they
#   are re-run and cleared by `_unstale`.
# - Segment & sub-chunk representation (`_segments`, `_sub_review`, `_find`, `_unmerge`, `_merge_again`,
#   `_split_punctuated`, `_upgrade`, `_set_flag`, `_clear_all`):
#   Speech is initially split into short pause-separated pieces (`cuts.py`), then merged across cuts into translation
#   units (`asr.merge_chunks`) with the original pieces preserved in `sub_chunks`. `_segments` builds one UI row per
#   chunk (with `inner_pauses` showing merged cuts). When ASR is re-run, `_unmerge` unpacks `sub_chunks` back into
#   short pieces, and `_merge_again` re-merges them while carrying over existing translations/dubs from `before` and
#   marking any chunk whose text changed with `retranslate` and `refresh`. After Gemini cleans up a merged chunk's
#   transcript, `_split_punctuated` distributes the cleaned words back across `sub_chunks` proportionally by word
#   count so sub-chunk views stay aligned. `_set_flag` and `_clear_all` propagate edit flags (`text_edited`,
#   `translation_edited`, `retranslate`, `refresh`) between a parent chunk and its `sub_chunks`.
# - Speaker & voice helpers (`_speakers`, `_speaker_numbers`, `_voices`):
#   `_speakers` tallies segment counts and durations per speaker, attaches gender info from `gender.load_details`
#   and portrait URLs from `portraits.load`, and includes manually added speakers (`added_speakers`) even when they
#   have 0 segments. `_voices` orders active speakers via `tts.by_talk_time` so the most prominent speakers get the
#   top-ranked voices from `tts.suggest_voices`.
# - Stage 1 — Ingest & diarization (`create_run`, `_diarize_step`, `_faces_step`, plus YouTube routes `youtube_info`,
#   `fetch_youtube`, `get_youtube`, `get_youtube_video`, `discard_youtube`):
#   `create_run` validates the upload or finished YouTube `fetch_id`, checks the Bodhan ASR key upfront (so a run
#   doesn't fail after minutes of GPU work), saves the video, and starts `_diarize_step`. `_diarize_step` trims the
#   video if a range was chosen, extracts `audio.wav`, separates `vocals.wav` and `bg_noise.wav`, runs
#   `diarization.diarize_vocals`, calls `_faces_step` (which acquires `_lipsync_slot`, runs `lipsync/run.sh faces`
#   via `_lipsync_proc`, applies face-based speaker fixes via `diarization.apply_faces`, and crops speaker avatars
#   via `portraits.build`), and finally cuts turns at pauses via `cuts.split_pieces`.
# - Stage 2 — ASR, cut checks & cleanup (`transcribe_run`, `_asr_step`, `_check_target`):
#   `transcribe_run` verifies every segment has a speaker (none left `null` by a split) and starts `_asr_step`.
#   `_asr_step` runs `cuts.transcribe_pieces` on each piece, waits `cuts.ASR_RETRY_DELAY_S` (180 s) to give failed
#   pieces one retry, saves `chunks_asr_raw.json`, asks Gemma which same-speaker cuts to join (`cuts.check_cuts`)
#   and which short segments to attach to a neighbor (`cuts.short_joins`), merges them (`asr.merge_chunks` or
#   `_merge_again`), cleans up punctuation and misheard words (`asr.punctuate_chunks`), and chains into
#   `_translate_step` if a `target_language` was requested.
# - Stage 3 — Translation & LLM review (`translate_run`, `_translate_step`, `default_review_prompt`,
#   `set_review_prompt`, `review_run`, `_review_step`, `_review_only_step`):
#   `_translate_step` batches segments through `translate.translate_chunks` and immediately runs `_review_step`,
#   which calls `review.review_chunks` (using any custom prompt saved by `set_review_prompt`) to fix translations
#   that are too long, literal, or wrong in gender. `review_run` (`_review_only_step`) retries failed reviews or,
#   with `redo=True`, calls `review.reset_chunks` to undo prior review edits and re-check from scratch.
# - Stage 4 — TTS & cadence dubbing (`dub_run`, `_dub_step`, `refit_run`, `_fit_step`):
#   `_dub_step` first translates any segments marked `retranslate` via `_retranslate`, synthesizes speech clips via
#   `tts.synthesize_chunks` (reusing unchanged clips), and calls `_fit_step`. `_fit_step` clears any outdated
#   lip-sync (`_clear_lipsync`) and runs `dubbing.build_speed_dub` to trim, loudness-match, cadence-align, and mix
#   the final `dubbed.mp4`. `refit_run` runs `_fit_step` alone without making any TTS API calls.
# - Stage 5 — Lip-sync (`lipsync_run`, `_lipsync_step`, `_clear_lipsync`, `_lipsync_info`, `_lipsync_proc`):
#   `_lipsync_step` waits on `_lipsync_slot` (so only one heavy GPU subprocess runs at a time) and calls
#   `_lipsync_proc` for `prepass` and `worker`, polling `lipsync/progress.json` every 2 seconds so the UI can show
#   live ETA and batch progress, then records stats via `_lipsync_info`.
# - User edits & single-segment refresh (`_edited_text`, `_edit_segment`, `edit_text`, `edit_translation`,
#   `edit_speaker`, `split_segment`, `add_speaker`, `set_speaker_gender`, `speaker_face`, `refresh_segment`,
#   `_retranslate`, `_refresh_step`, `list_runs`, `get_run`, `delete_run`):
#   `edit_text`, `edit_translation`, and `edit_speaker` use `_edit_segment` to update a segment under `_lock` and
#   flag it `retranslate` / `refresh`. `split_segment` splits a diarized piece at timestamp `at` into two pieces
#   (leaving the second with `speaker=None` so the user assigns it before transcribing); in a transcribed run it
#   splits the merged chunk instead (`_split_merged`: the piece under `at` is cut in two with no text, later chunks
#   and their tts/ and dub/ files are numbered up by one) and starts `_refresh_step` on both parts at once.
#   `add_speaker` creates a new speaker ID with manual gender and optional voice. `refresh_segment` launches
#   `_refresh_step`, which redoes only those chunks: ASR of pieces with no transcript and their clean-up,
#   `_retranslate` (preserving unedited sub-chunk manual translations) and the check of the new translations,
#   `tts.synthesize_chunks` for those chunks, `dubbing.refit_segments` (splicing the new audio into the existing dub
#   track at the run's speed floor), and incremental lip-sync (`worker --update t0,t1 --speakers ...`) for the
#   affected time span and speakers (including `moved_from` if the segment changed speaker, and `dub_before`, where
#   a split chunk's old dub played).

"""Studio flow (/v2): upload → separate → diarize → cut each speaker's turns at their
pauses (cuts.py), then stop and wait for the user; on request, ASR, with every segment published as soon as its
transcript comes back (failed ones tried once more a few minutes later), then Gemma judges every cut between two
segments of one speaker and the cuts it joins are merged, the merged chunks are cleaned (punctuation, capitals,
misheard words, fillers; asr.punctuate_chunks), then (if a target
language was picked) batched translation, published batch by batch, then a check of the translations by an
LLM (review.py) that rewrites the ones that would run long or read wrongly (run again on request); on request, a dub: TTS per segment
with the voices the user picked, each chunk fitted on its own (dubbing.FIT_DESCRIPTION), mixed with the
background; on request, lip-sync of the dubbed video (lipsync/). Every finished step is
saved, so past runs reopen where they stopped without redoing anything.

Reuses the pipeline's components (trim / audio extraction / Mel-Band RoFormer separation from main.py,
diarization.py, cuts.py, asr.py, translate.py, review.py, tts.py, dubbing.py). Each run is a folder in storage/
with its run.json."""

import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

try:
    from . import asr, cuts, diarization, dubbing, gender, portraits, review, translate, tts, youtube
except ImportError:
    import asr
    import cuts
    import diarization
    import dubbing
    import gender
    import portraits
    import review
    import translate
    import tts
    import youtube

router = APIRouter(prefix="/v2")

RUN_ID = re.compile(r"^[0-9a-f]{32}$")

# The furthest stage a run has reached. Redoing an earlier stage keeps it (and the results after it).
STAGES = ["diarized", "transcribed", "translated", "dubbed"]

# Statuses while a step runs in the background; a run in one of these can't start another step
RUNNING = {
    "uploaded", "trimming", "extracting_audio", "separating", "diarizing", "chunking", "transcribing", "translating",
    "reviewing", "synthesizing", "dubbing", "deleting", "lipsync_queued", "lipsync_analysing", "lipsyncing",
    "refreshing",
}

# Lip-sync (lipsync/run.sh: a memory-capped subprocess on a free GPU). One job at a time across the app, since
# it takes a whole GPU; the others wait as lipsync_queued.
LIPSYNC = Path(__file__).resolve().parent.parent / "lipsync"
_lipsync_slot = threading.Semaphore(1)

# Set by main.py: storage root, ffmpeg binary, and the pipeline's trim / extract / separate helpers
_cfg: dict = {}


def configure(storage_dir: Path, ffmpeg_bin: str, trim, extract_audio, separate):
    _cfg.update(storage_dir=storage_dir, ffmpeg_bin=ffmpeg_bin, trim=trim, extract_audio=extract_audio, separate=separate)
    youtube.configure(storage_dir)


# In-memory run records. A record is replaced, never changed in place, so a request can serialise one
# while a step's thread moves on. `version` goes up with every change.
runs: dict[str, dict] = {}
_lock = threading.Lock()


def _set(run_id: str, /, **fields):
    with _lock:
        old = runs.get(run_id, {})
        runs[run_id] = {**old, **fields, "version": old.get("version", 0) + 1}


def _claim(run_id: str, status: str) -> bool:
    """Set the run to `status` unless a step is already running. Returns whether it was set."""
    with _lock:
        old = runs.get(run_id, {})
        if old.get("status") in RUNNING:
            return False
        runs[run_id] = {**old, "status": status, "error": None, "version": old.get("version", 0) + 1}
        return True


def _start(run_id: str, step, *args):
    """Run a step in a background thread; the UI follows it by polling GET /v2/runs/{id}."""

    def run():
        try:
            step(run_id, *args)
        except Exception as exc:
            _set(run_id, status="error", error=str(exc), failed_at=runs.get(run_id, {}).get("status"))

    threading.Thread(target=run, daemon=True).start()


def _run_dir(run_id: str) -> Path:
    if not RUN_ID.match(run_id):
        raise HTTPException(status_code=404, detail="no run with this id")
    return _cfg["storage_dir"] / run_id


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --- run.json: what a run is, and how far it got ---


def _save_info(jdir: Path, info: dict):
    (jdir / "run.json").write_text(json.dumps(info, indent=2, ensure_ascii=False))


def _read_info(jdir: Path) -> dict | None:
    """run.json of a studio run; None if the folder has none."""
    if (jdir / "run.json").exists():
        return json.loads((jdir / "run.json").read_text())
    return None


MERGED_KEYS = {"id", "speaker", "start", "end", "cut_start", "cut_end", "text", "text_raw", "punctuated", "error", "sub_chunks", "wps", "pause_share", "slow"}


def _segments(chunks: list[dict]) -> list[dict]:
    """What the UI shows: one row per chunk, i.e. per merged chunk once the cuts are checked (before that, per
    segment of the pause cuts), as it is translated, checked and dubbed. `parts` is how many segments were merged
    into it and `inner_pauses` the cuts merged away ({at, duration, reason}). Builds new dicts, so it doubles as a
    snapshot."""
    rows = []
    for c in chunks:
        subs = c.get("sub_chunks") or [c]
        rows.append({
            "id": c["id"],
            "parent_id": c["id"],
            "speaker": c["speaker"],
            "start": c["start"],
            "end": c["end"],
            "text": c.get("text"),
            "error": c.get("error"),
            "parts": len(subs),
            "wps": c.get("wps"),
            "pause_share": c.get("pause_share"),
            "slow": bool(c.get("slow")),
            "inner_pauses": [
                {"at": a["end"], "duration": round(b["start"] - a["end"], 3), "reason": a.get("short_reason") or a.get("cut_reason")}
                for a, b in zip(subs, subs[1:])
            ],
            "translation": c.get("translation"),
            "translation_overflow": None,
            "translation_error": c.get("translation_error"),
            "translation_original": c.get("translation_original"),
            "review": _sub_review(c, c),
            "review_error": c.get("review_error"),
            "tts": bool(c.get("tts_file")),
            "tts_voice": c.get("tts_voice"),
            "tts_duration": c.get("tts_duration"),
            "tts_error": c.get("tts_error"),
            "dub": c.get("dub"),
            "dub_error": c.get("dub_error"),
            "text_edited": any(x.get("text_edited") for x in [c, *subs]),
            "translation_edited": any(x.get("translation_edited") for x in [c, *subs]),
            "retranslate": bool(c.get("retranslate")),
            "refresh": bool(c.get("refresh")),
        })
    return rows


def _sub_review(c: dict, s: dict) -> dict | None:
    """The check's result for the merged chunk `c`, as seen from its segment `s`: "reviewed" is the segment's
    slice of the edit."""
    r = c.get("review")
    if not r or s is c:
        return r
    return {**r, "reviewed": s.get("translation_reviewed")}


def _find(chunks: list[dict], seg_id: int):
    """The chunk with the UI row id `seg_id`, twice (the row is the whole chunk, so it is also the segment edited).
    (None, None) if there is no such chunk."""
    c = next((c for c in chunks if c["id"] == seg_id), None)
    return c, c


def _unmerge(chunks: list[dict]) -> list[dict]:
    """The short segments of the merged chunks, with their texts, errors and edits, as before the merge."""
    return [dict(s) for c in chunks for s in c.get("sub_chunks", [c])]


def _merge_again(before: list[dict], shorts: list[dict], joins: set[int], commas: set[int] | None = None) -> list[dict]:
    """merge_chunks across the cuts in `joins` (a comma at those in `commas`), keeping what each merged chunk had in
    the earlier pass (translation, check, speech, dub). A chunk whose text changed is marked for translating again."""
    merged = asr.merge_chunks(shorts, joins=joins, commas=commas)
    old = {c["id"]: c for c in before if c.get("sub_chunks")}
    for c in merged:
        prev = old.get(c["id"])
        if prev is None:
            continue
        for k, v in prev.items():
            if k not in MERGED_KEYS:
                c.setdefault(k, v)
        if prev.get("text") != c.get("text") and prev.get("translation") is not None:
            for unit in [c, *c["sub_chunks"]]:
                unit["retranslate"] = unit["refresh"] = True
        if c.get("translation") is not None:
            translate.map_sub_translations(c)
    return merged


def _split_punctuated(c: dict):
    """A merged chunk's punctuated text cut back into its segments, by their share of its words (each segment's
    ASR text kept in text_raw). Left as it is when the chunk isn't punctuated or a segment would get no words."""
    subs = [s for s in c.get("sub_chunks") or [] if s.get("text")]
    if not (c.get("punctuated") and c.get("text") and subs):
        return
    words = c["text"].split()
    counts = [len((s.get("text_raw") or s["text"]).split()) for s in subs]
    total = sum(counts)
    if not total:
        return
    cum, bounds = 0, [0]
    for n in counts:
        cum += n
        bounds.append(round(cum * len(words) / total))
    if any(b <= a for a, b in zip(bounds, bounds[1:])):
        return
    for s, a, b in zip(subs, bounds, bounds[1:]):
        s.setdefault("text_raw", s["text"])
        s["text"] = " ".join(words[a:b])
        s["punctuated"] = True


def _upgrade(jdir: Path, chunks: list[dict]) -> list[dict]:
    """Chunks saved before the short segments were shown: each segment gets the fields the merge now copies
    (from chunks_asr_raw.json, else its chunk's), and its slice of the chunk's translation."""
    if not any(s.get("speaker") is None for c in chunks for s in c.get("sub_chunks") or []):
        return chunks
    raw_path = jdir / "chunks_asr_raw.json"
    raw = {r["id"]: r for r in json.loads(raw_path.read_text())} if raw_path.exists() else {}
    for c in chunks:
        for s in c.get("sub_chunks") or []:
            r = raw.get(s["id"], {})
            s.setdefault("speaker", r.get("speaker", c["speaker"]))
            s.setdefault("cut_start", r.get("cut_start", s["start"]))
            s.setdefault("cut_end", r.get("cut_end", s["end"]))
        if c.get("translation") is not None:
            translate.map_sub_translations(c)
    (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
    return chunks


def _set_flag(c: dict, sub: dict, name: str, on: bool = True):
    """Mark the segment `sub` of chunk `c` with `name`; the chunk carries the mark while any of its segments does.
    Pass on=False to clear it."""
    if on:
        sub[name] = True
        c[name] = True
        return
    if sub is c:  # the whole chunk was edited: its segments' marks go too
        _clear_all(c, name)
        return
    sub.pop(name, None)
    if not any(s.get(name) for s in c.get("sub_chunks") or []):
        c.pop(name, None)


def _clear_all(c: dict, *names: str):
    """Clear the marks on the chunk and on each of its segments."""
    for unit in [c, *(c.get("sub_chunks") or [])]:
        for name in names:
            unit.pop(name, None)


def _reached(info: dict, stage: str) -> bool:
    return info["stage"] in STAGES and STAGES.index(info["stage"]) >= STAGES.index(stage)


def _advance(info: dict, stage: str):
    """Set the run's stage, unless it has already got further (a redo of an earlier stage)."""
    if not _reached(info, stage):
        info["stage"] = stage


def _mark_stale(info: dict, chunks: list[dict], *names: str):
    """Redoing a stage keeps the results after it, but they no longer match. Note the ones that exist:
    "translation", "dub", "lipsync". Each is cleared when its stage is run again."""
    exist = {
        "translation": any(c.get("translation") for c in chunks),
        "dub": bool(info.get("dub")),
        "lipsync": bool(info.get("lipsync")),
    }
    info["stale"] = sorted(set(info.get("stale", [])) | {n for n in names if exist[n]})


def _unstale(info: dict, *names: str):
    info["stale"] = sorted(set(info.get("stale", [])) - set(names))


def _speakers(run_id: str, chunks: list[dict]) -> list[dict]:
    """Per speaker: segment count, seconds of speech, the detected gender ("female", "male", "unknown";
    None when diarization.json has none) and the URL of their face (portraits.py; None without one). Speakers
    the user added (run.json `added_speakers`) are listed even with no segment; segments with no speaker (left
    by a split) count for no one."""
    jdir = _run_dir(run_id)
    genders, faces = gender.load_details(jdir), portraits.load(jdir)
    added = (_read_info(jdir) or {}).get("added_speakers", [])
    out: dict[int, dict] = {}
    for n in added:
        out[n] = {"speaker": n, "segments": 0, "seconds": 0.0}
    for c in _segments(chunks):
        if c["speaker"] is None:
            continue
        s = out.setdefault(c["speaker"], {"speaker": c["speaker"], "segments": 0, "seconds": 0.0})
        s["segments"] += 1
        s["seconds"] += c["end"] - c["start"]
    return [
        {
            **s,
            "seconds": round(s["seconds"], 1),
            "gender": genders.get(s["speaker"], {}).get("gender"),
            "gender_confidence": genders.get(s["speaker"], {}).get("confidence"),
            "gender_manual": bool(genders.get(s["speaker"], {}).get("manual")),
            "added": s["speaker"] in added,
            "face_url": f"/v2/runs/{run_id}/speakers/{s['speaker']}/face?v={faces[s['speaker']]}"
            if s["speaker"] in faces else None,
        }
        for s in sorted(out.values(), key=lambda s: s["speaker"])
    ]


def _asr_done(chunks: list[dict]) -> int:
    return sum(1 for x in _segments(chunks) if x["text"] is not None or x["error"])


def _translate_total(chunks: list[dict]) -> int:
    """Chunks translation works on: those with text (failed or empty transcripts are skipped)."""
    return sum(1 for x in _segments(chunks) if x["text"])


def _translate_done(chunks: list[dict]) -> int:
    return sum(1 for x in _segments(chunks) if x["text"] and (x["translation"] is not None or x["translation_error"]))


def _review_total(chunks: list[dict]) -> int:
    """Chunks the translation check works on: those with a translation that the user didn't edit."""
    return sum(1 for c in chunks if c.get("translation") and not review.edited(c))


def _review_done(chunks: list[dict]) -> int:
    return sum(
        1 for c in chunks
        if c.get("translation") and not review.edited(c) and (c.get("review") or c.get("review_error"))
    )


def _tts_total(chunks: list[dict]) -> int:
    """Chunks TTS works on: those with a translation."""
    return sum(1 for x in _segments(chunks) if x["translation"])


def _tts_done(chunks: list[dict]) -> int:
    return sum(1 for x in _segments(chunks) if x["translation"] and (x["tts"] or x["tts_error"]))


def _voices(jdir: Path, info: dict, chunks: list[dict]) -> dict:
    """A voice per speaker, as {"1": voice}: the last dub's voices, the others assigned automatically by the
    detected gender, the longest speaker first (None where the gender is unknown: the user picks)."""
    # the longest speaker gets the best voice; segments left without a speaker by a split don't count
    speakers = tts.by_talk_time([c for c in chunks if c["speaker"] is not None])
    chosen = {int(s): v for s, v in (info.get("voices") or {}).items()}
    return tts.suggest_voices(jdir, speakers, info.get("target_language"), chosen)


def _record(run_id: str, info: dict, chunks: list[dict]) -> dict:
    """A run's full state after a finished step, or loaded from disk."""
    return {
        "run_id": run_id,
        "name": info["name"],
        "created": info["created"],
        "language": info["language"],
        "language_name": asr.LANGUAGES.get(info["language"], info["language"]),
        "range": info.get("range"),
        "stage": info["stage"],
        "stale": info.get("stale", []),
        "timings": info.get("timings", {}),
        "asr_failed": info.get("asr_failed"),
        "target_language": info.get("target_language"),
        "target_language_name": translate.LANGUAGES.get(info.get("target_language"), info.get("target_language")),
        "translation_failed": info.get("translation_failed"),
        "num_speakers": info.get("num_speakers"),
        "input_url": f"/download/{run_id}/input",
        "speakers": _speakers(run_id, chunks),
        "segments": _segments(chunks),
        "asr_done": _asr_done(chunks),
        "asr_total": len(_segments(chunks)),
        "translate_done": _translate_done(chunks),
        "translate_total": _translate_total(chunks),
        "review": info.get("review"),
        "review_prompt": info.get("review_prompt") or review.PROMPT,
        "review_prompt_custom": bool(info.get("review_prompt")),
        "review_done": _review_done(chunks),
        "review_total": _review_total(chunks),
        "voices": _voices(_run_dir(run_id), info, chunks) if info.get("target_language") else {},
        "tts_failed": info.get("tts_failed"),
        "tts_style": info.get("tts_style"),
        "tts_done": _tts_done(chunks),
        "tts_total": _tts_total(chunks),
        "dub": info.get("dub"),
        "dubbed_audio_url": f"/download/{run_id}/dubbed_audio" if info["stage"] == "dubbed" else None,
        "dubbed_video_url": f"/download/{run_id}/dubbed_video" if info["stage"] == "dubbed" else None,
        "lipsync": info.get("lipsync"),
        "lipsync_video_url": f"/download/{run_id}/lipsynced_video" if info.get("lipsync") else None,
        "refreshes": info.get("refreshes", 0),
        "deleted_segments": info.get("deleted_segments", []),
    }


def _load(run_id: str):
    """A saved run's folder, run info and chunks. Puts the run in memory if it isn't. 404 if none."""
    jdir = _run_dir(run_id)
    info = _read_info(jdir) if jdir.is_dir() else None
    if info is None:
        raise HTTPException(status_code=404, detail="no saved run with this id")
    chunks = _upgrade(jdir, json.loads((jdir / "chunks.json").read_text()))
    if run_id not in runs:
        _set(run_id, **_record(run_id, info, chunks), status=info["stage"])
    return jdir, info, chunks


def _summary(record: dict) -> dict:
    return {
        "run_id": record["run_id"],
        "name": record.get("name"),
        "created": record.get("created"),
        "language": record.get("language"),
        "range": record.get("range"),
        "status": record.get("status"),
        "stage": record.get("stage"),
        "target_language": record.get("target_language"),
        "segments": len(record.get("segments") or []),
        "num_speakers": record.get("num_speakers"),
    }


# --- endpoints ---


@router.get("/runs")
def list_runs():
    """Past runs (saved after diarization), plus runs still being processed or failed before that,
    newest first."""
    out = {}
    for d in _cfg["storage_dir"].iterdir():
        if not (RUN_ID.match(d.name) and d.is_dir()):
            continue
        record = runs.get(d.name)
        if record and record.get("stage"):  # in memory: its live status
            out[d.name] = _summary(record)
            continue
        info = _read_info(d)
        if info:
            chunks = _upgrade(d, json.loads((d / "chunks.json").read_text()))
            out[d.name] = _summary({**_record(d.name, info, chunks), "status": info["stage"]})
    for run_id, record in runs.items():  # not saved yet: still before diarization finished, or failed there
        if run_id not in out:
            out[run_id] = _summary(record)
    return sorted(out.values(), key=lambda r: r["created"] or "", reverse=True)[:50]


@router.post("/youtube/info")
def youtube_info(url: str = Body(..., embed=True)):
    """Title, length and thumbnail of a YouTube link, without downloading it, so the part to download can be
    picked."""
    try:
        return youtube.probe(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/youtube")
def fetch_youtube(
    url: str = Body(...),
    height: int = Body(youtube.MAX_HEIGHT),
    start: float | None = Body(None),
    end: float | None = Body(None),
):
    """Start downloading a YouTube video (at most 720p), or only start..end of it (seconds; at most 60 min),
    to start a run from. Poll GET /v2/youtube/{fetch_id}; when it's "ready", create the run with that
    fetch_id."""
    try:
        return youtube.start(url, height, _cfg["ffmpeg_bin"], start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/youtube/{fetch_id}")
def get_youtube(fetch_id: str):
    rec = youtube.get(fetch_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="no download with this id")
    return rec


@router.get("/youtube/{fetch_id}/video")
def get_youtube_video(fetch_id: str):
    path = youtube.video_path(fetch_id)
    if path is None:
        raise HTTPException(status_code=404, detail="the video isn't downloaded (yet)")
    return FileResponse(path, media_type="video/mp4")


@router.delete("/youtube/{fetch_id}")
def discard_youtube(fetch_id: str):
    if not youtube.discard(fetch_id):
        raise HTTPException(status_code=404, detail="no download with this id")
    return {"fetch_id": fetch_id, "deleted": True}


@router.post("/runs")
async def create_run(
    file: UploadFile | None = File(None),
    fetch_id: str | None = Form(None),
    language: str = Form(...),
    range_start: float | None = Form(None),
    range_end: float | None = Form(None),
):
    """Upload a video (or give the fetch_id of a finished YouTube download), the spoken language, and
    optionally the portion to work on. In the background: trim, extract audio, separate, diarize, chunk.
    Stops at status "diarized"."""
    if (file is None) == (fetch_id is None):
        raise HTTPException(status_code=400, detail="send either a file or a fetch_id")
    if fetch_id is not None and youtube.video_path(fetch_id) is None:
        raise HTTPException(status_code=400, detail="that download isn't ready (or doesn't exist)")
    if language not in asr.LANGUAGES:
        raise HTTPException(status_code=400, detail=f"unsupported language: {language}")
    portion = None
    if range_start is not None or range_end is not None:
        start = max(range_start or 0.0, 0.0)
        if range_end is not None and range_end <= start:
            raise HTTPException(status_code=400, detail="the portion's end must be after its start")
        portion = [round(start, 3), None if range_end is None else round(range_end, 3)]
    try:
        asr.api_key("asr")  # fail now rather than after diarization
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    run_id = uuid.uuid4().hex
    jdir = _cfg["storage_dir"] / run_id
    jdir.mkdir(parents=True)

    # a trimmed upload is kept as original.*; input.* is always the video the run works on
    suffix = ".mp4" if file is None else Path(file.filename or "").suffix or ".mp4"
    upload_path = jdir / f"{'original' if portion else 'input'}{suffix}"
    source_url = source_section = None
    if file is None:
        fetched = youtube.take(fetch_id, upload_path)
        name, source_url, source_section = fetched["title"], fetched["url"], fetched.get("section")
    else:
        name = file.filename or "video"
        with upload_path.open("wb") as f:
            shutil.copyfileobj(file.file, f)

    info = {
        "run_id": run_id,
        "name": name,
        "source_url": source_url,
        "source_section": source_section,
        "created": _now(),
        "language": language,
        "range": portion,
        "stage": None,
    }
    _set(
        run_id,
        **{k: info[k] for k in ("run_id", "name", "created", "language", "range", "stage")},
        language_name=asr.LANGUAGES[language],
        status="uploaded",
        segments=[],
        speakers=[],
        timings={},
    )
    _start(run_id, _diarize_step, jdir, upload_path, info)
    return runs[run_id]


@router.get("/runs/{run_id}")
def get_run(run_id: str):
    """A run's live state: from memory while it's known, otherwise loaded from disk."""
    if run_id in runs:
        return runs[run_id]
    _load(run_id)
    return runs[run_id]


def _check_target(info: dict, target: str | None):
    """400 for an unknown target language; 500 if translation would need a key that isn't set."""
    if target is None:
        return
    if target not in translate.LANGUAGES:
        raise HTTPException(status_code=400, detail=f"unsupported target language: {target}")
    if target != info["language"]:  # same language: the text is copied, no requests
        try:
            asr.api_key("translate")
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))


@router.post("/runs/{run_id}/transcribe")
def transcribe_run(run_id: str, body: dict = Body(default={})):
    """ASR for a diarized run, in the background. Each segment is published as soon as its transcript
    arrives. With {"target_language": code}, the transcripts are then translated in batches, each batch
    published as it returns. A run that's already transcribed is returned as it is (no requests), unless
    {"redo": true}: then every segment is transcribed again, optionally in another {"language": code}. The
    translation, dub and lip-sync are kept but marked outdated (`stale`) until they are run again."""
    jdir, info, chunks = _load(run_id)
    redo = bool(body.get("redo"))
    if _reached(info, "transcribed") and not redo:
        return runs[run_id]
    if any(c["speaker"] is None for c in chunks):
        raise HTTPException(status_code=409, detail="give every segment a speaker first")
    language = body.get("language") or None
    if language is not None and language not in asr.LANGUAGES:
        raise HTTPException(status_code=400, detail=f"unsupported language: {language}")
    target = body.get("target_language") or None
    _check_target(info, target)
    try:
        asr.api_key("asr")
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    if not _claim(run_id, "transcribing"):
        raise HTTPException(status_code=409, detail="a step is already running for this run")
    # known from the start, so the UI can show that translation follows
    if not redo or target:  # a redo without a target keeps the one it had
        _set(run_id, target_language=target, target_language_name=translate.LANGUAGES.get(target))
    _start(run_id, _asr_step, jdir, info, target, redo, language)
    return runs[run_id]


@router.post("/runs/{run_id}/translate")
def translate_run(run_id: str, body: dict = Body(default={})):
    """Translation alone, for a transcribed run: one that was transcribed without a target, or whose
    translation failed. Body {"target_language": code}. A translated run is returned as it is, unless
    {"redo": true}: then every segment is translated (and checked) again, optionally to another target.
    The dub and lip-sync are kept but marked outdated until they are run again."""
    jdir, info, _ = _load(run_id)
    redo = bool(body.get("redo"))
    if _reached(info, "translated") and not redo:
        return runs[run_id]
    if not _reached(info, "transcribed"):
        raise HTTPException(status_code=409, detail="transcribe the run first")
    target = body.get("target_language") or info.get("target_language")
    if not target:
        raise HTTPException(status_code=400, detail="target_language is required")
    _check_target(info, target)
    if not _claim(run_id, "translating"):
        raise HTTPException(status_code=409, detail="a step is already running for this run")
    chunks = json.loads((jdir / "chunks.json").read_text())
    _start(run_id, _translate_step, jdir, info, chunks, target, redo)
    return runs[run_id]


@router.get("/review-prompt")
def default_review_prompt():
    """The system prompt the translation check uses unless a run has its own."""
    return {"prompt": review.PROMPT, "max_chars": review.MAX_PROMPT_CHARS}


@router.put("/runs/{run_id}/review-prompt")
def set_review_prompt(run_id: str, body: dict = Body(default={})):
    """Save this run's own system prompt for the translation check. {"prompt": text}; an empty prompt, or the
    default text, goes back to the default. {source} and {target} in it are replaced by the language names.
    Nothing is run: POST /review uses it."""
    jdir, info, _ = _load(run_id)
    prompt = str(body.get("prompt") or "").strip()
    if len(prompt) > review.MAX_PROMPT_CHARS:
        raise HTTPException(status_code=400, detail=f"the prompt is longer than {review.MAX_PROMPT_CHARS} characters")
    with _lock:  # held throughout, so no step can start meanwhile
        if runs.get(run_id, {}).get("status") in RUNNING:
            raise HTTPException(status_code=409, detail="a step is already running for this run")
        if not prompt or prompt == review.PROMPT.strip():
            info.pop("review_prompt", None)
        else:
            info["review_prompt"] = prompt
        _save_info(jdir, info)
    _set(run_id, review_prompt=info.get("review_prompt") or review.PROMPT, review_prompt_custom=bool(info.get("review_prompt")))
    return runs[run_id]


@router.post("/runs/{run_id}/review")
def review_run(run_id: str, body: dict = Body(default={})):
    """The translation check, again: it runs on its own after every translation, and this retries or redoes it.
    It reads the translations with the run's system prompt (see PUT /review-prompt) and applies its edits, each
    of which can be undone. Segments already checked keep their result, so this checks only the ones not checked yet or that
    failed. With {"redo": true} every edit is undone first and all segments are checked again. A dubbed run
    keeps its dub, marked outdated if the check changed any translation."""
    jdir, info, chunks = _load(run_id)
    if not _reached(info, "translated"):
        raise HTTPException(status_code=409, detail="translate the run first")
    if info.get("target_language") == info["language"]:
        raise HTTPException(status_code=409, detail="the translation is the transcript copied; there is nothing to check")
    try:
        review.api_key()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    if not _claim(run_id, "reviewing"):
        raise HTTPException(status_code=409, detail="a step is already running for this run")
    _start(run_id, _review_only_step, jdir, info, chunks, bool(body.get("redo")))
    return runs[run_id]


def _edited_text(body: dict) -> str:
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="the text can't be empty")
    if len(text) > 5000:
        raise HTTPException(status_code=400, detail="the text is too long (at most 5000 characters)")
    return text


def _edit_segment(run_id: str, seg_id: int, stage: str, edit):
    """Load the run, check it's editable, apply `edit(info, chunk, segment)` to the short segment `seg_id` and its
    merged chunk, and save chunks.json."""
    jdir, info, _ = _load(run_id)
    if not _reached(info, stage):
        raise HTTPException(status_code=409, detail=f"the run isn't {stage} yet")
    with _lock:  # held throughout, so no step can start meanwhile
        if runs.get(run_id, {}).get("status") in RUNNING:
            raise HTTPException(status_code=409, detail="a step is already running for this run")
        chunks = json.loads((jdir / "chunks.json").read_text())
        c, s = _find(chunks, seg_id)
        if c is None:
            raise HTTPException(status_code=404, detail="no segment with this id")
        edit(info, c, s)
        (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
    _set(run_id, segments=_segments(chunks))
    return runs[run_id]


@router.put("/runs/{run_id}/segments/{seg_id}/text")
def edit_text(run_id: str, seg_id: int, body: dict = Body(default={})):
    """The user's own transcript for a segment: body {"text": ...}. Once the segment has a translation, it is
    marked `retranslate` and `refresh`: POST .../refresh translates it again (and redoes its dub and lip-sync).
    Edited segments are never sent to the translation check."""
    text = _edited_text(body)

    def edit(info, c, s):
        if text == s.get("text"):
            return
        s["text"] = text
        s.pop("error", None)
        _set_flag(c, s, "text_edited")
        if s is not c:  # the merged chunk is translated as one: its text is its segments'
            c["text"] = " ".join(x["text"].strip() for x in c["sub_chunks"] if x.get("text") and x["text"].strip())
            if not any(x.get("error") for x in c["sub_chunks"]):
                c.pop("error", None)
        # once translated (or the run is), it needs its own translation; else the translation step does it
        if c.get("translation") is not None or _reached(info, "translated"):
            _set_flag(c, s, "retranslate")
            _set_flag(c, s, "refresh")

    return _edit_segment(run_id, seg_id, "transcribed", edit)


@router.put("/runs/{run_id}/segments/{seg_id}/translation")
def edit_translation(run_id: str, seg_id: int, body: dict = Body(default={})):
    """The user's own translation for a segment: body {"text": ...}. Replaces the check's result and any
    pending re-translation. In a dubbed run the segment is marked `refresh`: POST .../refresh redoes its
    speech, its fit and its lip-sync."""
    text = _edited_text(body)

    def edit(info, c, s):
        if text == s.get("translation") and not s.get("retranslate"):
            return
        for k in ("translation_error", "review", "review_error", "translation_original"):
            c.pop(k, None)
        _set_flag(c, s, "retranslate", on=False)
        _set_flag(c, s, "translation_edited")
        if s is c:
            review.set_translation(c, text)
        else:  # the merged chunk is spoken as one: its translation is its segments', joined
            s["translation"] = text
            review.set_translation(c, " ".join(x["translation"] for x in c["sub_chunks"] if x.get("translation")))
        _set_flag(c, s, "refresh", on=info["stage"] == "dubbed")

    return _edit_segment(run_id, seg_id, "translated", edit)


@router.put("/runs/{run_id}/segments/{seg_id}/speaker")
def edit_speaker(run_id: str, seg_id: int, body: dict = Body(default={})):
    """Give a segment to another of the run's speakers: body {"speaker": n}. A merged chunk moves whole. In a
    dubbed run the segment is marked `refresh`: POST .../refresh redoes its speech with its new speaker's voice,
    and its lip-sync for both speakers (`moved_from` keeps the earlier ones, whose old clips there must go)."""
    speaker = body.get("speaker")
    _, info, chunks = _load(run_id)
    if not isinstance(speaker, int) or speaker not in _speaker_numbers(info, chunks):
        raise HTTPException(status_code=400, detail="speaker must be one of the run's speakers")

    def edit(info, c, s):
        if c["speaker"] == speaker:
            return
        if info["stage"] == "dubbed":
            c["moved_from"] = sorted({*c.get("moved_from", []), c["speaker"]} - {speaker})
        for unit in [c, *(c.get("sub_chunks") or [])]:
            unit["speaker"] = speaker
        if info["stage"] == "dubbed":
            _set_flag(c, c, "refresh")

    _edit_segment(run_id, seg_id, "diarized", edit)
    _set(run_id, speakers=_speakers(run_id, json.loads((_run_dir(run_id) / "chunks.json").read_text())))
    return runs[run_id]


def _speaker_numbers(info: dict, chunks: list[dict]) -> set[int]:
    """The run's speakers: those with segments and those the user added."""
    return {c["speaker"] for c in chunks if c["speaker"] is not None} | set(info.get("added_speakers", []))


@router.post("/runs/{run_id}/segments/split")
def split_segment(run_id: str, body: dict = Body(default={})):
    """Split the segment playing at body {"at": seconds} in two there. Each part must be at least cuts.MIN_PIECE_S
    long. The segments are numbered again in time order, and any chunks_asr_raw.json is removed, so a redo starts
    from the split segments.

    Before transcription (stage "diarized"), the first part keeps the speaker; the second has none (speaker null)
    until one is picked, and the run can't be transcribed meanwhile.

    Once transcribed, both parts keep the speaker (the second can be moved after) and the merged chunk is split
    (_split_merged): its piece playing at `at`, if any, is cut in two with no text, and both parts are marked
    `refresh` (and `retranslate` once translated). Their refresh starts at once (status "refreshing", as POST
    .../refresh, which also retries it): ASR of the cut piece, clean-up, translation and check, then in a dubbed run
    speech, fit and lip-sync of both parts."""
    at = body.get("at")
    if not isinstance(at, (int, float)):
        raise HTTPException(status_code=400, detail="at must be a time in seconds")
    jdir, info, _ = _load(run_id)
    merged = info["stage"] != "diarized"
    if merged:
        _refresh_keys(info, need_asr=True, translate=_reached(info, "translated"))
    with _lock:  # held throughout, so no step can start meanwhile
        if runs.get(run_id, {}).get("status") in RUNNING:
            raise HTTPException(status_code=409, detail="a step is already running for this run")
        chunks = json.loads((jdir / "chunks.json").read_text())
        i = next((i for i, c in enumerate(chunks) if c["start"] < at < c["end"]), None)
        if i is None:
            raise HTTPException(status_code=404, detail="no segment is playing at this time")
        c = chunks[i]
        if at - c["start"] < cuts.MIN_PIECE_S or c["end"] - at < cuts.MIN_PIECE_S:
            raise HTTPException(status_code=400, detail="too close to the segment's edge to split")
        at = round(float(at), 3)
        if merged:
            ids = _split_merged(jdir, info, chunks, i, at)
        else:
            first, second = dict(c), dict(c)
            first.update(end=at, cut_end=at, pause_after=0.0, forced_after=False)
            second.update(start=at, cut_start=at, speaker=None)
            for part in (first, second):  # a transcript of the whole segment fits neither part
                part["text"] = None
                for k in ("error", "asr_attempts", "failed_at"):
                    part.pop(k, None)
            chunks[i : i + 1] = [first, second]
            for n, x in enumerate(chunks):
                x["id"] = n
        (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
        (jdir / "chunks_asr_raw.json").unlink(missing_ok=True)
        if merged:  # claimed under the lock, so nothing starts between the split and its refresh
            old = runs.get(run_id, {})
            runs[run_id] = {**old, "status": "refreshing", "error": None, "version": old.get("version", 0) + 1}
    if not merged:
        _set(run_id, segments=_segments(chunks), asr_total=len(chunks), asr_done=_asr_done(chunks),
             speakers=_speakers(run_id, chunks))
        return runs[run_id]
    _set(run_id, **_record(run_id, info, chunks), refresh={"segment": i, "segments": ids, "step": None},
         lipsync_progress=None)
    _start(run_id, _refresh_step, jdir, info, chunks, ids)
    return runs[run_id]


# what a piece cut in two loses: its transcript and everything made from it
_CUT_PIECE_KEYS = (
    "error", "asr_attempts", "failed_at", "text_raw", "punctuated", "text_edited", "wps", "pause_after", "slow",
    "translation", "translation_original", "translation_reviewed", "translation_overflow", "translation_edited",
    "retranslate", "refresh",
)


def _split_merged(jdir: Path, info: dict, chunks: list[dict], i: int, at: float) -> list[int]:
    """Split the merged chunk chunks[i] of a transcribed run at `at`, in place: between two of its pieces, or by
    cutting the piece playing at `at` in two (each part >= cuts.MIN_PIECE_S, no text; 400 if too close to its
    edge). Both parts are merged chunks again (asr.merge_chunks), with the speaker, marked `refresh` (and
    `retranslate` once translated) and not `punctuated`, so their refresh redoes the clean-up; a part with a
    segment the user edited keeps the mark. The old chunk's speech and dub clips are deleted; where its dub played
    is kept in `dub_before` for the lip-sync update, as is any pending `moved_from`. The chunks after are numbered
    up by one, with their tts/ and dub/ files and dub units; the pieces are numbered again 0..P-1. Chunks fitted in
    one block with the old chunk (a dub from before every chunk was fitted alone) are marked `refresh` too.
    Returns the ids to refresh."""
    c = chunks[i]
    cid = c["id"]
    subs = c.get("sub_chunks") or [c]
    k = next((k for k, s in enumerate(subs) if s["start"] < at < s["end"]), None)
    if k is None:  # between two pieces: no piece needs a new transcript
        before = [dict(s) for s in subs if s["end"] <= at]
        after = [dict(s) for s in subs if s["start"] >= at]
    else:
        s = subs[k]
        if at - s["start"] < cuts.MIN_PIECE_S or s["end"] - at < cuts.MIN_PIECE_S:
            raise HTTPException(status_code=400, detail="too close to the edge of a segment's piece to split")
        a, b = dict(s), dict(s)
        a.update(end=at, cut_end=at, forced_after=False)
        b.update(start=at, cut_start=at)
        for part in (a, b):
            part["text"] = None
            for key in _CUT_PIECE_KEYS:
                part.pop(key, None)
        for key in ("cut_reason", "short_reason"):  # the reason for the join after the piece: b's now
            a.pop(key, None)
        before, after = [dict(x) for x in subs[:k]] + [a], [b] + [dict(x) for x in subs[k + 1 :]]

    by_id = {x["id"]: x for x in chunks}
    d = c.get("dub")
    span = [c["start"], c["end"]]
    block = []
    if d:  # where its dub played, as in dubbing.refit_segments
        u0 = by_id[d["unit"]]["start"]
        ps = u0 + (c["start"] - u0) / d["speed"]
        span = [round(min(c["start"], ps), 3), round(max(c["end"], ps + d["duration"]), 3)]
        block = [x for x in chunks if x is not c and x.get("dub") and x["dub"]["unit"] == d["unit"]]
        if d["unit"] == cid:
            (jdir / "dub" / f"{cid:04d}.wav").unlink(missing_ok=True)
    if c.get("tts_file"):
        (jdir / c["tts_file"]).unlink(missing_ok=True)

    parts = []
    for g in (before, after):
        part = asr.merge_chunks(g, joins={x["id"] for x in g})[0]
        part["punctuated"] = False
        for flag in ("text_edited", "translation_edited"):
            if any(x.get(flag) for x in part["sub_chunks"]):
                part[flag] = True
        part["refresh"] = True
        if _reached(info, "translated"):
            part["retranslate"] = True
        if info["stage"] == "dubbed":
            part["dub_before"] = span
            if c.get("moved_from"):
                part["moved_from"] = c["moved_from"]
        parts.append(part)

    for x in reversed(chunks[i + 1 :]):  # numbered up by one, from the end, so no file is overwritten
        n = x["id"] + 1
        if x.get("tts_file") and (jdir / x["tts_file"]).exists():
            (jdir / x["tts_file"]).rename(jdir / "tts" / f"{n:04d}.wav")
            x["tts_file"] = f"tts/{n:04d}.wav"
        if (jdir / "dub" / f"{x['id']:04d}.wav").exists():
            (jdir / "dub" / f"{x['id']:04d}.wav").rename(jdir / "dub" / f"{n:04d}.wav")
        x["id"] = n
    chunks[i : i + 1] = parts
    for n, x in enumerate(chunks):
        x["id"] = n
        if x.get("dub") and x["dub"]["unit"] > cid:
            x["dub"]["unit"] += 1
    for n, piece in enumerate(p for x in chunks for p in x.get("sub_chunks") or []):
        piece["id"] = n
    for x in block:
        _set_flag(x, x, "refresh")
    return sorted({cid, cid + 1, *(x["id"] for x in block)})


@router.delete("/runs/{run_id}/segments/{seg_id}")
def delete_segment(run_id: str, seg_id: int):
    """Delete a segment: its span then keeps the original audio and video. The chunk leaves chunks.json (every later
    step ignores it; run.json `deleted_segments` keeps what it was), the chunks after it are numbered down by one
    and any chunks_asr_raw.json is removed, so a redo of the transcription doesn't bring it back. In a dubbed run
    its speech and dub clips are deleted and the dub is mixed again (_remix_step, status "refreshing", as a
    refresh): with no segment there, the original vocals play over the background, as in any gap; if the run was
    lip-synced, that span is lip-synced again, so the original frames show where its clips were."""
    jdir, info, _ = _load(run_id)
    dubbed = info["stage"] == "dubbed"
    with _lock:  # held throughout, so no step can start meanwhile
        if runs.get(run_id, {}).get("status") in RUNNING:
            raise HTTPException(status_code=409, detail="a step is already running for this run")
        chunks = json.loads((jdir / "chunks.json").read_text())
        i = next((i for i, c in enumerate(chunks) if c["id"] == seg_id), None)
        if i is None:
            raise HTTPException(status_code=404, detail="no segment with this id")
        if len(chunks) == 1:
            raise HTTPException(status_code=409, detail="the run's only segment can't be deleted")
        c = chunks[i]
        span, speakers = _remove_chunk(jdir, chunks, i)
        info = _read_info(jdir)
        info["deleted_segments"] = [*info.get("deleted_segments", []), {
            "start": c["start"], "end": c["end"], "speaker": c["speaker"], "text": c.get("text"),
            "translation": c.get("translation"), "deleted": _now(),
        }]
        _save_info(jdir, info)
        (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
        (jdir / "chunks_asr_raw.json").unlink(missing_ok=True)
        if dubbed:  # claimed under the lock, so nothing starts between the deletion and the new mix
            old = runs.get(run_id, {})
            runs[run_id] = {**old, "status": "refreshing", "error": None, "version": old.get("version", 0) + 1}
    if not dubbed:
        _set(run_id, **_record(run_id, info, chunks))
        return runs[run_id]
    _set(run_id, **_record(run_id, info, chunks), refresh={"segment": None, "segments": [], "step": None, "deleted": True},
         lipsync_progress=None)
    _start(run_id, _remix_step, jdir, info, chunks, span, speakers)
    return runs[run_id]


def _remove_chunk(jdir: Path, chunks: list[dict], i: int) -> tuple[list[float], list[int]]:
    """Take chunks[i] out, in place: its tts/ and dub/ clips deleted, the chunks after it numbered down by one with
    their files and dub units, the pieces numbered again 0..P-1. Chunks fitted in one block with it (a dub from
    before every chunk was fitted alone) lose their dub and are marked `refresh` (with `dub_before`). Returns where
    its dub (and the block's) played, or its own span, and the speakers there, for the lip-sync update."""
    c = chunks.pop(i)
    cid = c["id"]
    by_id = {x["id"]: x for x in [*chunks, c]}

    def played(x):  # where x's dub played, as in dubbing.refit_segments
        d = x["dub"]
        u0 = by_id[d["unit"]]["start"]
        ps = u0 + (x["start"] - u0) / d["speed"]
        return [round(min(x["start"], ps), 3), round(max(x["end"], ps + d["duration"]), 3)]

    span, speakers = [c["start"], c["end"]], {c["speaker"]}
    d = c.get("dub")
    if d:
        span = played(c)
        for x in chunks:
            if x.get("dub") and x["dub"]["unit"] == d["unit"]:
                x["dub_before"] = played(x)
                span = [min(span[0], x["dub_before"][0]), max(span[1], x["dub_before"][1])]
                speakers.add(x["speaker"])
                x.pop("dub")
                _set_flag(x, x, "refresh")
        (jdir / "dub" / f"{d['unit']:04d}.wav").unlink(missing_ok=True)
    if c.get("tts_file"):
        (jdir / c["tts_file"]).unlink(missing_ok=True)

    for x in chunks[i:]:  # numbered down by one, from the start, so no file is overwritten
        n = x["id"] - 1
        if x.get("tts_file") and (jdir / x["tts_file"]).exists():
            (jdir / x["tts_file"]).rename(jdir / "tts" / f"{n:04d}.wav")
            x["tts_file"] = f"tts/{n:04d}.wav"
        if (jdir / "dub" / f"{x['id']:04d}.wav").exists():
            (jdir / "dub" / f"{x['id']:04d}.wav").rename(jdir / "dub" / f"{n:04d}.wav")
        x["id"] = n
    for x in chunks:
        if x.get("dub") and x["dub"]["unit"] > cid:
            x["dub"]["unit"] -= 1
    for n, piece in enumerate(p for x in chunks for p in x.get("sub_chunks") or []):
        piece["id"] = n
    return span, sorted(s for s in speakers if s is not None)


@router.post("/runs/{run_id}/speakers")
def add_speaker(run_id: str, body: dict = Body(default={})):
    """A new speaker, with no segment yet: body {"gender": "female" | "male", "voice": one of tts.ALL_VOICES or
    null}. Numbered after every speaker the run has had; listed in run.json `added_speakers`, their gender saved in
    diarization.json (marked `manual`, as set_speaker_gender) and their voice, if any, in run.json `voices`, so the
    suggestions and the next dub keep it. Returns the record, with the new speaker's number as `added_speaker`.
    Such a speaker has no face and no diarization turns, so the lip-sync finds no person for them."""
    gender_value, voice = body.get("gender"), body.get("voice") or None
    if gender_value not in ("female", "male"):
        raise HTTPException(status_code=400, detail='gender must be "female" or "male"')
    if voice is not None and voice not in tts.ALL_VOICES:
        raise HTTPException(status_code=400, detail=f"unknown voice: {voice}")
    jdir, _, chunks = _load(run_id)
    with _lock:  # held throughout, so no step can start meanwhile
        if runs.get(run_id, {}).get("status") in RUNNING:
            raise HTTPException(status_code=409, detail="a step is already running for this run")
        info = _read_info(jdir)
        path = jdir / "diarization.json"
        data = json.loads(path.read_text())
        known = _speaker_numbers(info, chunks) | {int(s) for s in data.get("genders") or {}} | {
            t["speaker"] for t in data.get("turns") or []
        }
        speaker = max(known, default=-1) + 1
        data.setdefault("genders", {})[str(speaker)] = {
            "gender": gender_value, "confidence": None, "seconds": 0, "manual": True,
        }
        path.write_text(json.dumps(data, indent=2))
        info["added_speakers"] = [*info.get("added_speakers", []), speaker]
        if voice:
            info["voices"] = {**(info.get("voices") or {}), str(speaker): voice}
        _save_info(jdir, info)
    fields = {"speakers": _speakers(run_id, chunks)}
    if info.get("target_language"):
        fields["voices"] = _voices(jdir, info, chunks)
    _set(run_id, **fields)
    return {**runs[run_id], "added_speaker": speaker}


@router.post("/runs/{run_id}/segments/{seg_id}/refresh")
def refresh_segment(run_id: str, seg_id: int):
    """Redo one edited segment (marked `refresh`) and nothing else: the transcript of a piece left without one by a
    split, and its clean-up; its translation if its transcript was edited (or split), and the check of a new
    translation; then, in a dubbed run, its speech with the run's voices and style, its fit spliced into the dub,
    and, if the run was lip-synced, the lip-sync of its part. Status "refreshing"; the record's `refresh` =
    {segment, segments, step} says which part is running."""
    jdir, info, chunks = _load(run_id)
    c, _ = _find(chunks, seg_id)  # the merged chunk is translated and dubbed as one, so it is refreshed whole
    if c is None:
        raise HTTPException(status_code=404, detail="no segment with this id")
    if not c.get("refresh"):
        raise HTTPException(status_code=409, detail="nothing to refresh: the segment wasn't edited since")
    _refresh_keys(info, need_asr=_needs_asr(c), translate=bool(c.get("retranslate")))
    if not _claim(run_id, "refreshing"):
        raise HTTPException(status_code=409, detail="a step is already running for this run")
    _set(run_id, refresh={"segment": seg_id, "segments": [seg_id], "step": None}, lipsync_progress=None)
    _start(run_id, _refresh_step, jdir, info, chunks, [seg_id])
    return runs[run_id]


def _needs_asr(c: dict) -> bool:
    """A piece of the merged chunk `c` has no transcript: cut in two by a split, or its ASR failed."""
    return any(s.get("text") is None for s in c.get("sub_chunks") or [c])


def _refresh_keys(info: dict, need_asr: bool, translate: bool):
    """500 if a refresh would need an API key that isn't set."""
    try:
        if need_asr:
            asr.api_key("asr")
        if translate and info.get("target_language") and info["target_language"] != info["language"]:
            asr.api_key("translate")
        if info["stage"] == "dubbed":
            asr.api_key("tts")
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/runs/{run_id}/speakers/{speaker}/gender")
def set_speaker_gender(run_id: str, speaker: int, body: dict = Body(default={})):
    """Corrects a speaker's gender: body {"gender": "female" | "male" | "unknown"}. Saved in diarization.json
    (marked `manual`), so the suggested voices and the next dub follow it; a dubbed run keeps its dub until it
    is dubbed again. "unknown" means the user has to pick that speaker's voice."""
    gender_value = body.get("gender")
    if gender_value not in ("female", "male", "unknown"):
        raise HTTPException(status_code=400, detail='gender must be "female", "male" or "unknown"')
    jdir, info, chunks = _load(run_id)
    if speaker not in _speaker_numbers(info, chunks):
        raise HTTPException(status_code=404, detail="no speaker with this number")
    with _lock:  # held throughout, so no step can start meanwhile
        if runs.get(run_id, {}).get("status") in RUNNING:
            raise HTTPException(status_code=409, detail="a step is already running for this run")
        path = jdir / "diarization.json"
        data = json.loads(path.read_text())
        entry = data.setdefault("genders", {}).setdefault(str(speaker), {"confidence": None, "seconds": 0})
        entry.update(gender=gender_value, manual=True)
        path.write_text(json.dumps(data, indent=2))
    fields = {"speakers": _speakers(run_id, chunks)}
    if info.get("target_language"):
        kept = {k: v for k, v in (info.get("voices") or {}).items() if k != str(speaker)}  # re-suggested
        fields["voices"] = _voices(jdir, {**info, "voices": kept}, chunks)
    _set(run_id, **fields)
    return runs[run_id]


@router.get("/runs/{run_id}/speakers/{speaker}/face")
def speaker_face(run_id: str, speaker: int):
    """A speaker's face, a small square JPEG (portraits.py); 404 if they have none."""
    path = portraits.path(_run_dir(run_id), speaker)
    if path is None:
        raise HTTPException(status_code=404, detail="no face for this speaker")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=31536000, immutable"})


@router.post("/runs/{run_id}/dub")
def dub_run(run_id: str, body: dict = Body(default={})):
    """TTS for every translated segment with the chosen voices, then the speed-up-only dub (dubbing.build_speed_dub),
    in the background. Body {"voices": {"<speaker>": voice}, "style": one of tts.STYLES or null}; speakers left out
    get a voice automatically, and no style means the neutral reading. A dubbed run can be dubbed
    again (other voices): TTS is redone for segments whose voice or style changed, or that failed, then the
    dub is redone. POST /refit redoes only the fit."""
    jdir, info, chunks = _load(run_id)
    if info["stage"] not in ("translated", "dubbed"):
        raise HTTPException(status_code=409, detail="translate the run first")
    voices = {}
    for s, v in (body.get("voices") or {}).items():
        if v not in tts.ALL_VOICES:
            raise HTTPException(status_code=400, detail=f"unknown voice: {v}")
        try:
            voices[int(s)] = v
        except ValueError:
            raise HTTPException(status_code=400, detail=f"invalid speaker: {s}")
    style = body.get("style") or None
    if style is not None and style not in tts.STYLES:
        raise HTTPException(status_code=400, detail=f"unknown speaking style: {style}")
    try:
        asr.api_key("tts")
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    if not _claim(run_id, "synthesizing"):
        raise HTTPException(status_code=409, detail="a step is already running for this run")
    _start(run_id, _dub_step, jdir, info, chunks, voices, style)
    return runs[run_id]


@router.post("/runs/{run_id}/refit")
def refit_run(run_id: str):
    """Redo only the fit and mix of a dubbed run from its stored TTS clips. No API requests."""
    jdir, info, chunks = _load(run_id)
    if info["stage"] != "dubbed":
        raise HTTPException(status_code=409, detail="dub the run first")
    if not _claim(run_id, "dubbing"):
        raise HTTPException(status_code=409, detail="a step is already running for this run")
    _start(run_id, _fit_step, jdir, info, chunks)
    return runs[run_id]


@router.post("/runs/{run_id}/lipsync")
def lipsync_run(run_id: str):
    """Lip-sync a dubbed run in the background: find who is speaking on screen, sync their mouths to their dub
    with LatentSync, keep only parts that pass a SyncNet check, paste them back -> lipsynced.mp4. Progress is in
    the record's `lipsync_progress`. Redoes any earlier lip-sync of the run."""
    jdir, info, chunks = _load(run_id)
    if info["stage"] != "dubbed" or not (jdir / "dubbed.mp4").exists():
        raise HTTPException(status_code=409, detail="dub the run first")
    if not _claim(run_id, "lipsync_queued"):
        raise HTTPException(status_code=409, detail="a step is already running for this run")
    _set(run_id, lipsync_progress=None)
    _start(run_id, _lipsync_step, jdir, info, chunks)
    return runs[run_id]


@router.delete("/runs/{run_id}")
def delete_run(run_id: str):
    """Delete a studio run: its folder in storage/ and its in-memory record. Not while a step is running (409)."""
    jdir = _run_dir(run_id)
    if not jdir.is_dir() and run_id not in runs:
        raise HTTPException(status_code=404, detail="no run with this id")
    # "deleting" is a running status, so no step can start while the folder is removed
    if not _claim(run_id, "deleting"):
        raise HTTPException(status_code=409, detail="a step is already running for this run")
    try:
        if jdir.is_dir():
            shutil.rmtree(jdir)
    except OSError as exc:
        _set(run_id, status="error", error=f"could not delete the run: {exc}")
        raise HTTPException(status_code=500, detail=f"could not delete the run: {exc}")
    with _lock:
        runs.pop(run_id, None)
    return {"run_id": run_id, "deleted": True}


# --- steps ---


def _diarize_step(run_id: str, jdir: Path, upload_path: Path, info: dict):
    video_path = upload_path
    if info["range"]:
        _set(run_id, status="trimming")
        video_path = jdir / "input.mp4"
        _cfg["trim"](upload_path, video_path, *info["range"])

    _set(run_id, status="extracting_audio", input_url=f"/download/{run_id}/input")
    audio_path = _cfg["extract_audio"](video_path, jdir)

    _set(run_id, status="separating")
    start = time.perf_counter()
    vocals_path = _cfg["separate"](audio_path, jdir)
    separation_s = time.perf_counter() - start

    _set(run_id, status="diarizing")
    start = time.perf_counter()
    turns = diarization.diarize_vocals(jdir, vocals_path, _cfg["ffmpeg_bin"])
    turns = _faces_step(run_id, jdir, video_path, turns)
    _set(run_id, status="chunking")
    chunks = cuts.split_pieces(jdir, turns)
    (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
    diarization_s = time.perf_counter() - start

    info.update(
        video=video_path.name,
        stage="diarized",
        num_speakers=len({t[0] for t in turns}),
        timings={"separation": round(separation_s, 2), "diarization": round(diarization_s, 2)},
    )
    _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks), status="diarized")


def _faces_step(run_id: str, jdir: Path, video_path: Path, turns):
    """Faces and Light-ASD on the original video (lipsync/faces.py, the lip-sync's GPU slot, still status
    "diarizing") -> faces.json, reused by the lip-sync pre-pass; its diarization fixes are recorded, and
    applied if diarization.ASD_APPLY, then each speaker's face is cropped (portraits.py). If it fails, the
    audio-only turns stay and no speaker has a face."""
    with _lipsync_slot:
        try:
            _lipsync_proc(run_id, jdir, "faces", video_path.name, log="faces.log")
        except Exception as exc:
            (jdir / "faces.json").unlink(missing_ok=True)
            return diarization.apply_faces(jdir, turns, error=str(exc))
    turns = diarization.apply_faces(jdir, turns)
    portraits.build(jdir, video_path, _cfg["ffmpeg_bin"])  # the final speakers' faces, for the UI
    return turns


def _asr_step(run_id: str, jdir: Path, info: dict, target: str | None, redo: bool = False, language: str | None = None):
    chunks = json.loads((jdir / "chunks.json").read_text())
    raw_path = jdir / "chunks_asr_raw.json"
    # the merged chunks of an earlier pass, whose translation and dub the new merge keeps
    before = chunks if any("sub_chunks" in c for c in chunks) else None
    if redo and raw_path.exists():  # a full redo starts again from the original diarization cuts
        chunks = json.loads(raw_path.read_text())
    elif before is not None:  # ASR works on the short segments
        chunks = _unmerge(chunks)
    if redo:  # every segment is sent again; what came after the transcript is kept, but outdated
        if language:
            info["language"] = language
        for c in chunks:
            c["text"] = None
            for k in ("error", "text_raw", "punctuated", "text_edited", "retranslate", "refresh", "wps", "pause_share", "pause_after", "slow"):
                c.pop(k, None)
        _mark_stale(info, chunks, "translation", "dub", "lipsync")
        _save_info(jdir, info)
        _set(run_id, language=info["language"], language_name=asr.LANGUAGES[info["language"]], stale=info["stale"])
    for c in chunks:  # a retry keeps the transcripts that arrived; only failed and missing segments are sent
        if c.get("error"):
            c["text"] = None
            c.pop("error")
    _set(run_id, segments=_segments(chunks), asr_done=_asr_done(chunks), asr_total=len(chunks), asr_note=None)

    def report():  # called after every chunk; the rows only change once the pieces are merged
        _set(run_id, asr_done=_asr_done(chunks))

    start = time.perf_counter()
    # one attempt per segment; the failed ones get one more, cuts.ASR_RETRY_DELAY_S after they failed
    cuts.transcribe_pieces(jdir, [c for c in chunks if c.get("text") is None], info["language"], progress=report)
    failed = [c for c in chunks if c.get("error")]
    if failed:
        retry_at = datetime.fromtimestamp(max(c["failed_at"] for c in failed) + cuts.ASR_RETRY_DELAY_S)
        _set(run_id, asr_note=f"{len(failed)} failed; one more try at {retry_at:%H:%M:%S}")
        for c in sorted(failed, key=lambda c: c["failed_at"]):
            time.sleep(max(c["failed_at"] + cuts.ASR_RETRY_DELAY_S - time.time(), 0))
            cuts.transcribe_pieces(jdir, [c], info["language"], progress=report)
    for c in chunks:
        c.pop("failed_at", None)
    (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
    if before is None or redo:  # the transcripts as they came back, for a redo
        raw_path.write_text(json.dumps(chunks, indent=2, ensure_ascii=False))

    # Gemma: which cuts between a speaker's segments to join, so they are translated (and dubbed) as one
    _set(run_id, asr_note="Gemma is checking which cuts to join")
    merges, cut_stats = cuts.check_cuts(
        jdir, chunks, info["language"], target or info.get("target_language") or cuts.DEFAULT_TARGET
    )
    joins = {chunks[i]["id"] for i in merges}
    # then a segment still too short joins a near neighbour, with a comma (Gemma picks the side when both are near)
    _set(run_id, asr_note="Gemma is joining segments that are too short")
    shorts, short_stats = cuts.short_joins(jdir, chunks, joins, info["language"])
    info["cut_check"] = {
        **{k: v for k, v in cut_stats.items() if k != "dropped"},
        "short_joins": len(shorts), "short_check": short_stats,
    }
    joins |= shorts
    chunks = (
        asr.merge_chunks(chunks, joins=joins, commas=shorts) if before is None
        else _merge_again(before, chunks, joins, shorts)
    )
    _set(run_id, segments=_segments(chunks), asr_note="Cleaning up the transcript")
    texts = {c["id"]: c.get("text") for c in chunks}
    try:  # the merged chunks; then each segment gets its part of the cleaned text
        info["punctuation"] = asr.punctuate_chunks(jdir, chunks, info["language"], info.get("name") or "")
    except Exception as exc:  # no OpenRouter key or a failed request: the transcripts stay as they are
        info["punctuation"] = {"error": str(exc)}
    for c in chunks:  # a chunk of an earlier pass, already translated, whose text changed (as in _merge_again)
        if c.get("text") != texts[c["id"]] and c.get("translation") is not None:
            for unit in [c, *c.get("sub_chunks", [])]:
                unit["retranslate"] = unit["refresh"] = True
    for c in chunks:
        _split_punctuated(c)
    (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
    _set(run_id, asr_note=None)
    report()
    failed = sum(1 for c in chunks if c.get("error"))

    _advance(info, "transcribed")
    info["asr_failed"] = failed
    info["timings"] = {**info.get("timings", {}), "asr": round(time.perf_counter() - start, 2)}
    if target:  # kept even if translation then fails, so a retry offers the same language
        info["target_language"] = target
    _save_info(jdir, info)  # saved before translating, so a failed translation keeps the transcripts
    if target is None:
        _set(run_id, **_record(run_id, info, chunks), status=info["stage"])
        return
    _set(run_id, **_record(run_id, info, chunks), status="translating")
    _translate_step(run_id, jdir, info, chunks, target, redo)


def _translate_step(run_id: str, jdir: Path, info: dict, chunks: list[dict], target: str, redo: bool = False):
    clear = redo or target != info.get("target_language")
    if clear:  # the dub and lip-sync are kept, but no longer match the new translation
        _mark_stale(info, chunks, "dub", "lipsync")
        info.pop("review", None)  # the check was of the old translation
    for c in chunks:  # a retry keeps the translations that arrived (same target); failed ones are sent again
        if clear:
            if c.get("tts_file"):  # see review.set_translation
                c.setdefault("tts_text", c.get("translation"))
            c.pop("translation", None)
            _clear_all(c, "review", "review_error", "translation_original", "translation_edited", "retranslate", "refresh")
        c.pop("translation_error", None)
    info["target_language"] = target
    _save_info(jdir, info)  # saved first, so translations kept on disk after a failure match the target
    _set(
        run_id,
        target_language=target,
        target_language_name=translate.LANGUAGES[target],
        segments=_segments(chunks),
        translate_done=_translate_done(chunks),
        translate_total=_translate_total(chunks),
    )

    def report():  # called after every batch
        _set(run_id, segments=_segments(chunks), translate_done=_translate_done(chunks))

    start = time.perf_counter()
    stats = translate.translate_chunks(jdir, chunks, info["language"], target, progress=report)

    info["translation_failed"] = stats["failed"]
    info["translation_requests"] = stats["requests"]
    info["timings"] = {**info.get("timings", {}), "translation": round(time.perf_counter() - start, 2)}
    _save_info(jdir, info)
    _set(run_id, translation_failed=stats["failed"], timings=info["timings"])

    _advance(info, "translated")
    _unstale(info, "translation")
    _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks))

    # the translation check runs at once on what was translated; POST /review retries or redoes it
    before = {c["id"]: c.get("translation") for c in chunks}
    _review_step(run_id, jdir, info, chunks)
    if not clear and any(c.get("translation") != before[c["id"]] for c in chunks):  # see _review_only_step
        _mark_stale(info, chunks, "dub", "lipsync")
        _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks), status=info["stage"])


def _review_step(run_id: str, jdir: Path, info: dict, chunks: list[dict]):
    """The translation check. A failure to check doesn't change the translations: they stay as they are, and
    the error is in info["review"] (POST /review retries). Skipped when the "translation" is the transcript
    copied."""
    if info["target_language"] == info["language"]:
        return
    _set(run_id, status="reviewing", review_done=_review_done(chunks), review_total=_review_total(chunks))

    def report():  # called after every window
        _set(run_id, segments=_segments(chunks), review_done=_review_done(chunks))

    start = time.perf_counter()
    try:
        stats = review.review_chunks(
            jdir, chunks, info["language"], info["target_language"], progress=report, prompt=info.get("review_prompt")
        )
    except Exception as exc:  # no key, or a bug: the run is still translated
        stats = {"model": review.MODEL, "error": str(exc)}
    stats["custom_prompt"] = bool(info.get("review_prompt"))
    info["review"] = stats
    info["timings"] = {**info.get("timings", {}), "review": round(time.perf_counter() - start, 2)}
    _save_info(jdir, info)


def _review_only_step(run_id: str, jdir: Path, info: dict, chunks: list[dict], redo: bool = False):
    before = {c["id"]: c.get("translation") for c in chunks}
    if redo:  # undo every edit and forget the results, so all segments are checked again
        review.reset_chunks(chunks)
        (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
        _set(run_id, segments=_segments(chunks))
    _review_step(run_id, jdir, info, chunks)
    if any(c.get("translation") != before[c["id"]] for c in chunks):  # the dub and lip-sync were made from the old text
        _mark_stale(info, chunks, "dub", "lipsync")
        _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks), status=info["stage"])


def _dub_step(run_id: str, jdir: Path, info: dict, chunks: list[dict], voices: dict, style: str | None):
    def report():  # called once after the previous TTS results are cleared, then after every segment
        _set(run_id, segments=_segments(chunks), tts_done=_tts_done(chunks), tts_total=_tts_total(chunks))

    pending = {c["id"] for c in chunks if c.get("retranslate")}  # edited transcripts not translated again yet
    if pending:
        _retranslate(jdir, info, chunks, pending)
    start = time.perf_counter()
    stats = tts.synthesize_chunks(
        jdir, chunks, info["target_language"], voices, progress=report, style=style, reuse=True
    )
    for c in chunks:  # the whole dub is redone from speech that matches each segment's text
        if not c.get("retranslate"):
            _clear_all(c, "refresh")
        c.pop("moved_from", None)  # the lip-sync is dropped with the old dub
    info["voices"] = stats["voices"]
    info["tts_style"] = style
    info["tts_failed"] = stats["failed"]
    info["timings"] = {**info.get("timings", {}), "tts": round(time.perf_counter() - start, 2)}
    _fit_step(run_id, jdir, info, chunks)


def _fit_step(run_id: str, jdir: Path, info: dict, chunks: list[dict]):
    _set(run_id, status="dubbing")
    _clear_lipsync(jdir, info)  # it no longer matches the new dub
    start = time.perf_counter()
    dub = dubbing.build_speed_dub(jdir, chunks, jdir / info["video"], _cfg["ffmpeg_bin"])

    info["stage"] = "dubbed"
    info["dub"] = dub
    _unstale(info, "dub")
    info["timings"] = {**info.get("timings", {}), "dub": round(time.perf_counter() - start, 2)}
    _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks), status="dubbed")


def _clear_lipsync(jdir: Path, info: dict):
    shutil.rmtree(jdir / "lipsync", ignore_errors=True)
    (jdir / "lipsynced.mp4").unlink(missing_ok=True)
    info.pop("lipsync", None)
    _unstale(info, "lipsync")


def _lipsync_step(run_id: str, jdir: Path, info: dict, chunks: list[dict]):
    with _lipsync_slot:
        start = time.perf_counter()
        _clear_lipsync(jdir, info)
        _save_info(jdir, info)
        (jdir / "lipsync").mkdir()
        _set(run_id, status="lipsync_analysing", lipsync=None, lipsync_video_url=None)
        _lipsync_proc(run_id, jdir, "prepass")
        _set(run_id, status="lipsyncing")
        _lipsync_proc(run_id, jdir, "worker")

    info["lipsync"] = _lipsync_info(jdir)
    info["timings"] = {**info.get("timings", {}), "lipsync": round(time.perf_counter() - start, 2)}
    _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks), status="dubbed", lipsync_progress=None)


def _lipsync_info(jdir: Path) -> dict:
    """run.json's `lipsync`, from the pre-pass's plan.json and the worker's clips.json."""
    plan = json.loads((jdir / "lipsync" / "plan.json").read_text())
    summary = json.loads((jdir / "lipsync" / "clips.json").read_text())["summary"]
    return {
        "people": plan["people"],
        "speaker_person": plan["speaker_person"],
        **{k: summary[k] for k in ("ranges", "kept", "rejected", "skipped", "range_seconds", "kept_seconds")},
        "times": summary["times_s"],
        "peak_ram_mb": summary["peak_anon_mb"],
        "peak_vram_mb": summary["peak_vram_mb"],
    }


def _retranslate(jdir: Path, info: dict, chunks: list[dict], ids: set[int]) -> list[int]:
    """Translate again the merged chunks in `ids` (a transcript of theirs was edited). The segments whose
    translation the user wrote, and whose transcript wasn't edited since, keep it in place of their slice of the
    new translation. A chunk whose request fails keeps its old translation and its `retranslate` mark, with
    translation_error. Returns the ids that failed."""
    todo = [c for c in chunks if c["id"] in ids]
    old = {c["id"]: (c.get("translation"), [s.get("translation") for s in c.get("sub_chunks") or []]) for c in todo}
    for c in todo:
        if c.get("tts_file"):  # see review.set_translation
            c.setdefault("tts_text", c.get("translation"))
        c["translation"] = None
        for k in ("review", "review_error", "translation_original"):
            c.pop(k, None)
    try:
        translate.translate_chunks(jdir, chunks, info["language"], info["target_language"], only=ids)
    finally:
        for c in todo:
            subs = c.get("sub_chunks") or []
            translation, slices = old[c["id"]]
            if c.get("translation") is None:  # failed: the segments get their old slices back
                for s, t in zip(subs, slices):
                    s["translation"] = t
                review.set_translation(c, translation)
                continue
            # segments with their own translation, whose transcript wasn't edited since, keep it
            mine = {s["id"] for s, t in zip(subs, slices) if s.get("translation_edited") and not s.get("retranslate") and t}
            if mine:
                for s, t in zip(subs, slices):
                    if s["id"] in mine:
                        s["translation"] = t
                review.set_translation(c, " ".join(s["translation"] for s in subs if s.get("translation")))
            _clear_all(c, "retranslate")
            for s in subs:
                if s["id"] not in mine:
                    s.pop("translation_edited", None)
            if not mine:
                c.pop("translation_edited", None)
        (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
    return [c["id"] for c in todo if c.get("retranslate")]


def _refresh_step(run_id: str, jdir: Path, info: dict, chunks: list[dict], seg_ids: list[int]):
    """Edited segments (one, or the parts of a split), the rest of the run untouched: the transcript of their
    pieces that have none (a split; one try each) and, then, the clean-up of those chunks (asr.punctuate_chunks
    with `only`; a failure keeps the raw text); their translation if their transcript was edited or split, and the
    check of those new translations (review.review_chunks with `only`); in a dubbed run, their speech (the run's
    voices and style), their fit (with the dub's speed floor) spliced into the dub (dubbing.refit_segments; a
    merged block from an older dub they were part of is taken apart, each of its segments fitted alone);
    if the run was lip-synced, the pre-pass again (it reuses faces.json) and the worker on the span where the dub
    changed (--update, with `dub_before`: where a split chunk's dub played), keeping the other clips. A failure
    leaves the segments marked `refresh`. `seg_ids` are the UI row ids, i.e. the merged chunks redone."""
    todo = [c for c in chunks if c["id"] in set(seg_ids)]
    ids = {c["id"] for c in todo}
    start = time.perf_counter()

    def step(name):
        _set(run_id, refresh={"segment": seg_ids[0], "segments": seg_ids, "step": name}, segments=_segments(chunks))

    asr_todo = [c for c in todo if _needs_asr(c)]
    if asr_todo:
        step("transcribing")
        pieces = [s for c in asr_todo for s in c.get("sub_chunks") or [c] if s.get("text") is None]
        for p in pieces:
            p.pop("error", None)
        try:
            cuts.transcribe_pieces(jdir, pieces, info["language"])
        finally:
            for c in asr_todo:  # the chunk's text is its pieces' (as asr.merge_chunks)
                subs = c["sub_chunks"]
                texts = [x["text"].strip() for x in subs if x.get("text") and x["text"].strip()]
                errors = [x["error"] for x in subs if x.get("error")]
                c["text"] = " ".join(texts) if texts else (None if errors else "")
                c["text_raw"] = " ".join(x.get("text_raw", x["text"]).strip() for x in subs if x.get("text"))
                c.pop("error", None)
                if not texts and errors:
                    c["error"] = "; ".join(errors)
                for p in subs:
                    p.pop("failed_at", None)
            asr.mark_slow(asr_todo)
            (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
        failed = [p for p in pieces if p.get("error")]
        if failed:
            raise RuntimeError(f"ASR failed: {failed[0]['error']}")

    # a new transcript, or a split one (its text is translated again, or not translated yet), is cleaned up; a
    # chunk whose earlier clean-up failed and that keeps its translation is left as it is
    clean = [
        c for c in todo
        if c.get("text") and not c.get("punctuated") and not c.get("text_edited")
        and (c in asr_todo or c.get("retranslate") or not _reached(info, "translated"))
    ]
    if clean:
        step("cleaning")
        try:
            asr.punctuate_chunks(jdir, chunks, info["language"], info.get("name") or "", only={c["id"] for c in clean})
        except Exception:  # no OpenRouter key or a failed request: the transcript stays as ASR gave it
            pass
        for c in clean:
            _split_punctuated(c)
        (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))

    for c in todo:  # an empty transcript has nothing to translate
        if c.get("retranslate") and not c.get("text"):
            _clear_all(c, "retranslate")
    retranslate = {c["id"] for c in todo if c.get("retranslate")}
    if retranslate:
        step("translating")
        failed = _retranslate(jdir, info, chunks, retranslate)
        if failed:
            c = next(c for c in todo if c["id"] in failed)
            raise RuntimeError(f"translation failed: {c.get('translation_error')}")
        if info["target_language"] != info["language"]:
            step("reviewing")
            try:
                review.review_chunks(
                    jdir, chunks, info["language"], info["target_language"], prompt=info.get("review_prompt"),
                    only=retranslate,
                )
            except Exception:  # no key, or a bug: the new translations stay as they are (POST /review retries)
                pass

    if info["stage"] == "dubbed":
        step("synthesizing")
        voices = {int(s): v for s, v in (info.get("voices") or {}).items()}
        stats = tts.synthesize_chunks(
            jdir, chunks, info["target_language"], voices, style=info.get("tts_style"), reuse=True, only=ids
        )
        info["tts_failed"] = stats["failed"]
        missing = [c for c in todo if c.get("translation") and not c.get("tts_file")]
        if missing:
            raise RuntimeError(f"speech failed: {missing[0].get('tts_error')}")

        step("dubbing")
        floor = (info.get("dub") or {}).get("speed_floor") or 1.0
        fit = dubbing.refit_segments(jdir, chunks, ids, jdir / info["video"], _cfg["ffmpeg_bin"], floor)
        info["dub"] = {**info["dub"], **fit["summary"]}
        info["refreshes"] = info.get("refreshes", 0) + 1  # the dub's files changed (the UI's cache key)
        _save_info(jdir, info)
        _set(run_id, **_record(run_id, info, chunks))

        if info.get("lipsync"):  # until this is done, the segments' `refresh` marks say their lip-sync is old
            spans = [fit["span"], *(c["dub_before"] for c in todo if c.get("dub_before"))]
            # a moved segment's old clips go too
            spk = sorted({*fit["speakers"], *(n for c in todo for n in c.get("moved_from", []))})
            _lipsync_update(run_id, jdir, info, step, spans, spk)

    for c in todo:
        _clear_all(c, "refresh")
        c.pop("moved_from", None)
        c.pop("dub_before", None)
    (jdir / "chunks.json").write_text(json.dumps(chunks, indent=2, ensure_ascii=False))
    info["timings"] = {**info.get("timings", {}), "refresh": round(time.perf_counter() - start, 2)}
    _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks), status=info["stage"], refresh=None, lipsync_progress=None)


def _lipsync_update(run_id: str, jdir: Path, info: dict, step, spans: list[list[float]], speakers: list[int]):
    """A lip-synced run whose dub changed in `spans`: the pre-pass again (it reuses faces.json) and the worker on
    their whole extent for `speakers` (--update), keeping the other clips. `step(name)` publishes the progress."""
    (jdir / "lipsync" / "progress.json").unlink(missing_ok=True)
    step("lipsync_queued")
    with _lipsync_slot:
        step("lipsync_analysing")
        _lipsync_proc(run_id, jdir, "prepass")
        step("lipsyncing")
        t0, t1 = min(a for a, _ in spans), max(b for _, b in spans)
        _lipsync_proc(run_id, jdir, "worker", "--update", f"{t0},{t1}", "--speakers", ",".join(map(str, speakers)))
    info["lipsync"] = _lipsync_info(jdir)
    info["refreshes"] = info.get("refreshes", 0) + 1


def _remix_step(run_id: str, jdir: Path, info: dict, chunks: list[dict], span: list[float], speakers: list[int]):
    """After a segment was deleted from a dubbed run (delete_segment): the dub mixed again from the clips there are
    (dubbing.remix), so its span plays the original vocals, then, if the run was lip-synced, the lip-sync of that
    span (_lipsync_update), so the original frames show there."""
    def step(name):
        _set(run_id, refresh={"segment": None, "segments": [], "step": name, "deleted": True})

    step("dubbing")
    info["dub"] = {**info["dub"], **dubbing.remix(jdir, chunks, jdir / info["video"], _cfg["ffmpeg_bin"])}
    info["refreshes"] = info.get("refreshes", 0) + 1  # the dub's files changed (the UI's cache key)
    _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks))
    if info.get("lipsync") and speakers:
        _lipsync_update(run_id, jdir, info, step, [span], speakers)
    _save_info(jdir, info)
    _set(run_id, **_record(run_id, info, chunks), status=info["stage"], refresh=None, lipsync_progress=None)


def _lipsync_proc(run_id: str, jdir: Path, step: str, *args: str, log: str | None = None):
    """Run one lip-sync step (lipsync/run.sh) to the end, publishing the worker's progress.json every 2 s.
    `log`: its log, relative to the run folder (default lipsync/<step>.log)."""
    log = log or f"lipsync/{step}.log"
    progress = jdir / "lipsync" / "progress.json"
    with open(jdir / log, "w") as f:
        proc = subprocess.Popen([str(LIPSYNC / "run.sh"), step, str(jdir), *args], stdout=f, stderr=subprocess.STDOUT)
        while proc.poll() is None:
            time.sleep(2)
            if progress.exists():
                try:
                    _set(run_id, lipsync_progress=json.loads(progress.read_text()))
                except (OSError, ValueError):
                    pass  # being replaced; the next read gets it
    if proc.returncode:
        text = (jdir / log).read_text(errors="replace")
        if "signal 9" in text:
            reason = "killed: it went over the lip-sync RAM cap"
        else:  # the last line that isn't /usr/bin/time's report
            lines = [l for l in text.splitlines() if l.strip() and not l.startswith("\t")]
            reason = lines[-1] if lines else f"exit code {proc.returncode}"
        raise RuntimeError(f"lip-sync {step} failed: {reason} (see {log})")
