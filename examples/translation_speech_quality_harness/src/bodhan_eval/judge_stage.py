import asyncio
import json
from typing import Any

from .cache import Cache, make_key
from .judge import (
    JudgeClient,
    JudgeResult,
    append_judge_flags,
    clean_judge_reply,
    judge_item,
)
from .models import Flag, Item

_JUDGE_CATEGORIES = {"addition", "mistranslation", "omission", "term"}


def has_judge_candidates(records: list[dict[str, Any]]) -> bool:
    return any(
        record.get("terminal_state") == "scored"
        and any(
            flag.get("suppressed_reason")
            or flag.get("category") in _JUDGE_CATEGORIES
            for flag in record.get("flags", [])
        )
        for record in records
    )


def _as_flag(value: dict[str, Any]) -> Flag:
    span = value.get("span")
    source_span = value.get("source_span")
    audio_span = value.get("audio_span_s")
    return Flag(
        category=value["category"],
        severity=value["severity"],
        modality=value["modality"],
        span=tuple(span) if isinstance(span, list) else span,
        source_span=tuple(source_span) if isinstance(source_span, list) else source_span,
        audio_span_s=tuple(audio_span) if isinstance(audio_span, list) else audio_span,
        evidence=value.get("evidence", {}),
        detectors=value.get("detectors", []),
        confidence=value.get("confidence", 0.0),
        suppressed_reason=value.get("suppressed_reason"),
    )


def _serialize_flag(flag: Flag) -> dict[str, Any]:
    return {
        "category": flag.category,
        "severity": flag.severity,
        "modality": flag.modality,
        "span": list(flag.span) if flag.span is not None else None,
        "source_span": (
            list(flag.source_span) if flag.source_span is not None else None
        ),
        "audio_span_s": (
            list(flag.audio_span_s) if flag.audio_span_s is not None else None
        ),
        "evidence": flag.evidence,
        "detectors": flag.detectors,
        "confidence": flag.confidence,
        "suppressed_reason": flag.suppressed_reason,
    }


def _candidate_hints(flags: list[dict[str, Any]]) -> str:
    return "\n".join(
        "category={}; detectors={}; target_span={}".format(
            flag["category"],
            ",".join(flag.get("detectors", [])),
            flag.get("span"),
        )
        for flag in flags
        if flag.get("suppressed_reason")
        or flag.get("category") in _JUDGE_CATEGORIES
    )


def _consensus_findings(
    blind: JudgeResult,
    confirmation: JudgeResult,
) -> JudgeResult:
    blind_keys = {
        (finding["category"], tuple(finding["span"]))
        for finding in blind.findings
    }
    findings = [
        finding
        for finding in confirmation.findings
        if (finding["category"], tuple(finding["span"])) in blind_keys
    ]
    return JudgeResult(
        findings=findings,
        discarded=blind.discarded + confirmation.discarded,
        suspected_injection=(
            blind.suspected_injection or confirmation.suspected_injection
        ),
        unavailable=blind.unavailable or confirmation.unavailable,
        error=blind.error or confirmation.error,
    )


def _mark_unchecked(record: dict[str, Any], status: str, error: str = "") -> None:
    """Record that the judge could not resolve this item's candidates.

    An item that already carries a confirmed (unsuppressed) deterministic finding stays
    ``scored``: the judge only adds corroboration, so losing it must not erase a finding
    the cheap checks already made. Items whose only signals are suppressed candidates stay
    fail-closed, because without the judge they are unresolved.
    """
    has_confirmed = any(
        not flag.get("suppressed_reason") for flag in record.get("flags", [])
    )
    if has_confirmed:
        record["degraded_checks"] = sorted(
            set(record.get("degraded_checks", [])) | {"judge_unavailable"}
        )
    else:
        record["terminal_state"] = "failed_checks"
        record["skipped_reason"] = None
        record["failed_checks"] = sorted(
            set(record.get("failed_checks", [])) | {"judge_unavailable"}
        )
    record["judge"] = {
        "status": status,
        "discarded": 0,
        "consensus_findings": 0,
        "suspected_injection": any(
            flag.get("evidence", {}).get("suspected_injection")
            for flag in record.get("flags", [])
        ),
        **({"error": error} if error else {}),
    }


def _cache_result(
    cache: Cache,
    model: str,
    base_url: str,
    pass_name: str,
    item: Item,
    candidate_hints: str | None,
    asr_transcript: str | None = None,
    result: JudgeResult | None = None,
    back_translation: str | None = None,
) -> JudgeResult | None:
    key_fields = {
        "source": item.source,
        "translation": item.translation,
        "lang": item.lang,
        "candidate_hints": candidate_hints or "",
        "asr_transcript": asr_transcript or "",
    }
    if back_translation:
        key_fields["back_translation"] = back_translation
    payload = json.dumps(
        key_fields,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    key = make_key(
        f"{base_url.rstrip('/')}/judge/{pass_name}",
        model,
        {"temperature": 0.0},
        payload,
    )
    if result is None:
        cached = cache.get(key)
        if not isinstance(cached, dict) or not isinstance(cached.get("findings"), list):
            return None
        sanitized = clean_judge_reply(
            json.dumps({"findings": cached["findings"]}, ensure_ascii=True),
            item.source,
            item.translation or "",
            item.lang,
        )
        return JudgeResult(
            findings=sanitized.findings,
            discarded=int(cached.get("discarded", 0)) + sanitized.discarded,
            suspected_injection=bool(cached.get("suspected_injection", False)),
            unavailable=sanitized.unavailable,
        )
    if not result.unavailable:
        safe_findings = [
            {
                key: finding[key]
                for key in (
                    "category",
                    "severity",
                    "target_quote",
                    "source_quote",
                    "rationale",
                )
            }
            for finding in result.findings
        ]
        cache.put(key, {
            "findings": safe_findings,
            "discarded": result.discarded,
            "suspected_injection": result.suspected_injection,
        })
    return result


async def run_judge_consistency(
    items: list[Item],
    records: list[dict[str, Any]],
    client: JudgeClient | None,
    cache: Cache | None,
    *,
    model: str,
    base_url: str,
    sample_size: int,
    runs: int = 3,
    refresh: bool = False,
) -> dict[str, Any]:
    """Measure whether repeated judge calls agree on a sample of candidate items.

    The measurement deliberately bypasses the per-call cache (a cached call always agrees
    with itself). The finished summary is cached under the exact sample, so an unchanged
    rerun reuses it at no cost and the report stays identical; ``refresh`` re-measures.
    """
    if client is None:
        return {
            "status": "not_configured",
            "sample_size": 0,
            "runs": runs,
            "flag_agreement": 0.0,
            "category_agreement": 0.0,
        }
    candidate_keys = [
        (record["id"], record["lang"])
        for record in sorted(records, key=lambda value: (value["id"], value["lang"]))
        if record.get("terminal_state") == "scored"
        and any(
            flag.get("suppressed_reason")
            or flag.get("category") in _JUDGE_CATEGORIES
            for flag in record.get("flags", [])
        )
    ]
    candidate_keys = candidate_keys[: max(0, sample_size)]
    item_map = {(item.id, item.lang): item for item in items}
    if not candidate_keys:
        return {
            "status": "insufficient_support",
            "sample_size": 0,
            "runs": runs,
            "flag_agreement": 0.0,
            "category_agreement": 0.0,
        }

    summary_key = None
    if cache is not None:
        summary_key = make_key(
            "judge_consistency", model, {"base_url": base_url, "runs": max(1, runs)},
            json.dumps(
                [
                    [key[0], key[1], item_map[key].source, item_map[key].translation]
                    for key in candidate_keys if key in item_map
                ],
                ensure_ascii=False, sort_keys=True,
            ).encode("utf-8"),
        )
        reused = None if refresh else cache.get(summary_key)
        if isinstance(reused, dict) and reused.get("status") == "ok":
            return reused

    flag_agreements: list[bool] = []
    category_agreements: list[bool] = []
    unavailable_count = 0
    errors: dict[str, int] = {}
    for key in candidate_keys:
        item = item_map.get(key)
        if item is None:
            unavailable_count += 1
            continue
        repeated: list[JudgeResult] = []
        record = next(
            value
            for value in records
            if (value["id"], value["lang"]) == key
        )
        candidate_hints = _candidate_hints(record.get("flags", []))
        for run_index in range(max(1, runs)):
            result = await _cached_judge_item(
                client,
                item,
                cache,
                model,
                base_url,
                f"consistency-{run_index}",
                candidate_hints=candidate_hints,
                cache_bypass=True,
                back_translation=record.get("back_translation"),
            )
            repeated.append(result)
            unavailable_count += int(result.unavailable)
            if result.unavailable:
                reason = result.error or "unknown"
                errors[reason] = errors.get(reason, 0) + 1
        if any(result.unavailable for result in repeated):
            continue  # agreement between failed calls is not consistency
        flag_states = [bool(result.findings) for result in repeated]
        flag_agreements.append(len(set(flag_states)) == 1)
        category_states = [
            frozenset(finding["category"] for finding in result.findings)
            for result in repeated
        ]
        category_agreements.append(len(set(category_states)) == 1)
    sample_count = len(flag_agreements)
    summary = {
        "status": "ok" if unavailable_count == 0 and sample_count else "partial",
        "sample_size": sample_count,
        "runs": max(1, runs),
        "flag_agreement": round(
            sum(flag_agreements) / sample_count if sample_count else 0.0,
            6,
        ),
        "category_agreement": round(
            sum(category_agreements) / sample_count if sample_count else 0.0,
            6,
        ),
        "unavailable": unavailable_count,
    }
    if errors:
        summary["errors"] = dict(sorted(errors.items()))
    if summary_key is not None and summary["status"] == "ok":
        cache.put(summary_key, summary)
    return summary


async def _cached_judge_item(
    client: JudgeClient,
    item: Item,
    cache: Cache | None,
    model: str,
    base_url: str,
    pass_name: str,
    candidate_hints: str | None = None,
    cache_bypass: bool = False,
    asr_transcript: str | None = None,
    back_translation: str | None = None,
) -> JudgeResult:
    if cache is not None and not cache_bypass:
        cached = _cache_result(
            cache, model, base_url, pass_name, item, candidate_hints,
            asr_transcript, back_translation=back_translation,
        )
        if cached is not None:
            return cached
    result = await judge_item(
        client,
        item.source,
        item.translation or "",
        item.lang,
        candidate_hints=candidate_hints,
        asr_transcript=asr_transcript,
        back_translation=back_translation,
    )
    if cache is not None and not cache_bypass:
        _cache_result(
            cache, model, base_url, pass_name, item, candidate_hints,
            asr_transcript, result, back_translation=back_translation,
        )
    return result


async def _judge_record(
    record: dict[str, Any],
    item: Item,
    candidates: list[dict[str, Any]],
    client: JudgeClient,
    cache: Cache | None,
    model: str,
    base_url: str,
    cache_bypass: bool,
    asr_transcript: str | None,
    *,
    swept: bool,
) -> None:
    """Blind pass, then a confirmation pass only if the blind pass found something."""
    original_flags = record.get("flags", [])
    back_translation = record.get("back_translation")

    def unavailable(error: str) -> None:
        if swept:
            # Nothing was flagged, so a missing judge degrades the item, it does not fail it.
            record["degraded_checks"] = sorted(
                set(record.get("degraded_checks", [])) | {"judge_unavailable"}
            )
            record["judge"] = {
                "status": "unavailable",
                "swept": True,
                "discarded": 0,
                "consensus_findings": 0,
                "suspected_injection": False,
                **({"error": error} if error else {}),
            }
        else:
            _mark_unchecked(record, "unavailable", error)

    blind = await _cached_judge_item(
        client, item, cache, model, base_url, "blind",
        cache_bypass=cache_bypass,
        asr_transcript=asr_transcript,
        back_translation=back_translation,
    )
    if blind.unavailable:
        unavailable(blind.error)
        return
    if blind.findings:
        confirmation = await _cached_judge_item(
            client, item, cache, model, base_url, "confirmation",
            candidate_hints=_candidate_hints(candidates),
            cache_bypass=cache_bypass,
            asr_transcript=asr_transcript,
            back_translation=back_translation,
        )
    else:
        # Consensus is blind AND confirmation, so a blind pass with no findings already
        # decides the item. Skipping the second call halves the calls on clean candidates.
        confirmation = JudgeResult([], 0, blind.suspected_injection, False)
    if confirmation.unavailable:
        unavailable(confirmation.error)
        return

    consensus = _consensus_findings(blind, confirmation)
    deterministic_flags = [_as_flag(flag) for flag in original_flags]
    merged_flags = append_judge_flags(deterministic_flags, consensus)
    record["flags"] = [_serialize_flag(flag) for flag in merged_flags]
    record["judge"] = {
        "status": "complete",
        "discarded": consensus.discarded,
        "consensus_findings": len(consensus.findings),
        "suspected_injection": consensus.suspected_injection,
        **({"swept": True} if swept else {}),
    }
    record["decisions"].append({
        "check": "llm_judge",
        "reason": (
            "unflagged item swept by blind and confirmation passes"
            if swept
            else "candidate corroborated by blind and confirmation passes"
        ),
    })


async def run_judge_stage(
    items: list[Item],
    records: list[dict[str, Any]],
    client: JudgeClient | None,
    *,
    enabled: bool,
    cache: Cache | None = None,
    model: str = "unconfigured",
    base_url: str = "",
    cache_bypass: bool = False,
    asr_transcripts: dict[tuple[str, str], str] | None = None,
    sweep_limit: int = 0,
    concurrency: int = 4,
) -> None:
    """Judge every candidate item, then sweep unflagged items up to ``sweep_limit`` items.

    Terminology and mistranslation errors are fluent, so no cheap check flags them: the
    judge is their only detector and cannot be gated on a cheap-check flag. Candidates are
    judged first so a spent quota never starves them. Unflagged items are swept in
    (id, lang) order, and anything beyond the limit is recorded as ``not_run``, never as clean.
    Up to ``concurrency`` items are judged at once; each task writes only its own record and
    the cache and circuit breaker are shared, so results do not depend on completion order.
    """
    gate = asyncio.Semaphore(max(1, concurrency))

    async def bounded(coro: Any) -> None:
        async with gate:
            await coro

    item_map = {(item.id, item.lang): item for item in items}
    asr = asr_transcripts or {}
    unflagged: list[dict[str, Any]] = []
    candidate_jobs: list[Any] = []
    for record in records:
        if record.get("terminal_state") != "scored":
            continue
        original_flags = record.get("flags", [])
        candidates = [
            flag for flag in original_flags
            if flag.get("suppressed_reason")
            or flag.get("category") in _JUDGE_CATEGORIES
        ]
        if not candidates:
            unflagged.append(record)
            continue
        item = item_map.get((record["id"], record["lang"]))
        if item is None or not item.translation:
            _mark_unchecked(record, "unavailable")
            continue
        if not enabled:
            _mark_unchecked(record, "disabled")
            if record["terminal_state"] == "failed_checks":
                record["failed_checks"] = ["judge_disabled_for_candidates"]
            continue
        if client is None:
            _mark_unchecked(record, "not_configured")
            continue
        candidate_jobs.append(bounded(_judge_record(
            record, item, candidates, client, cache, model, base_url, cache_bypass,
            asr.get((item.id, item.lang)), swept=False,
        )))
    await asyncio.gather(*candidate_jobs)

    if not enabled or client is None or sweep_limit <= 0:
        return
    unflagged.sort(key=lambda record: (record["id"], record["lang"]))
    sweep_jobs: list[Any] = []
    for index, record in enumerate(unflagged):
        item = item_map.get((record["id"], record["lang"]))
        if item is None or not item.translation:
            continue
        if index >= sweep_limit:
            record["judge"] = {"status": "not_run", "reason": "sweep_limit"}
            continue
        sweep_jobs.append(bounded(_judge_record(
            record, item, [], client, cache, model, base_url, cache_bypass,
            asr.get((item.id, item.lang)), swept=True,
        )))
    await asyncio.gather(*sweep_jobs)
