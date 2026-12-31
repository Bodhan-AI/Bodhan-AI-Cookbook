"""Back-translation stage: Indic-Translate (target ``en``) on each translation sentence.

Runs after the free checks and before the judge. Its findings are model-dependent, so a single
signal stays a suppressed candidate for the judge unless the evidence is overwhelming or a free
check flagged the same category (see ``checks.roundtrip.roundtrip_flags``).
"""

import asyncio
from collections import defaultdict
from typing import Any, Protocol

import httpx

from .budget import Budget
from .checks.roundtrip import (
    Cutoffs,
    RoundTrip,
    build_roundtrip,
    derive_cutoffs,
    roundtrip_flags,
)
from .client.bodhan import TranslateResult
from .client.errors import BodhanAPIError, BudgetExhausted
from .combine import combine_flags
from .judge_stage import _as_flag, _serialize_flag
from .models import Item
from .spans import sentence_split


class Translator(Protocol):
    async def translate(
        self,
        text: str,
        target_language: str,
        *,
        script: str = "native",
        max_output_tokens: int | None = None,
    ) -> TranslateResult: ...


BACK_TRANSLATION_MAX_TOKENS = 256


def _reason(error: Exception) -> str:
    if isinstance(error, BudgetExhausted):
        return "budget_limit" if error.code == "budget_exhausted" else "provider_credit_exhausted"
    if isinstance(error, BodhanAPIError):
        return f"api_error:{error.status}:{error.code or 'unknown'}"
    if isinstance(error, httpx.HTTPError):
        return "transport_error"
    return "invalid_response"


async def _back_translate_item(
    item: Item,
    client: Translator,
    budget: Budget,
    gate: asyncio.Semaphore,
    stop: asyncio.Event,
) -> tuple[list[str] | None, str | None]:
    sentences = [seg.text for seg in sentence_split(item.translation or "", item.lang)]
    if not sentences:
        return None, "no_sentences"

    async def one(sentence: str) -> str:
        if stop.is_set():
            raise BudgetExhausted(429, "provider credit exhausted earlier", "stopped")
        estimate = budget.estimate_translate(BACK_TRANSLATION_MAX_TOKENS)
        if not budget.can_afford(estimate):
            budget.record_skip("roundtrip_budget_limit", estimate)
            raise BudgetExhausted(429, "budget hard cap reached", "budget_exhausted")
        async with gate:
            result = await client.translate(
                sentence, "en", max_output_tokens=BACK_TRANSLATION_MAX_TOKENS
            )
        if result.truncated:
            raise ValueError("back-translation truncated")
        if not result.text.strip():
            raise ValueError("empty back-translation")
        return result.text

    try:
        return list(await asyncio.gather(*(one(s) for s in sentences))), None
    except (BudgetExhausted, BodhanAPIError, httpx.HTTPError, ValueError) as error:
        reason = _reason(error)
        if reason == "provider_credit_exhausted":
            stop.set()
        return None, reason


async def run_roundtrip_stage(
    items: list[Item],
    records: list[dict[str, Any]],
    client: Translator | None,
    budget: Budget,
    *,
    enabled: bool = True,
    concurrency: int = 4,
) -> dict[str, Cutoffs]:
    """Attach back-translation findings to scored records. Returns the per-language cutoffs used."""
    item_map = {(item.id, item.lang): item for item in items}
    todo = [
        (record, item_map[(record["id"], record["lang"])])
        for record in records
        if record.get("terminal_state") == "scored"
        and (record["id"], record["lang"]) in item_map
        and (item_map[(record["id"], record["lang"])].translation or "").strip()
    ]
    if not enabled or client is None:
        reason = "roundtrip_disabled" if not enabled else "roundtrip_not_configured"
        for record, _ in todo:
            record["decisions"].append({"check": "roundtrip", "reason": reason})
            record["degraded_checks"] = sorted(set(record.get("degraded_checks", [])) | {reason})
        return {}

    gate = asyncio.Semaphore(max(1, concurrency))
    stop = asyncio.Event()
    outcomes = await asyncio.gather(
        *(_back_translate_item(item, client, budget, gate, stop) for _, item in todo)
    )

    built: list[tuple[dict[str, Any], Item, RoundTrip]] = []
    for (record, item), (back, error) in zip(todo, outcomes, strict=True):
        if back is None:
            record["decisions"].append({"check": "roundtrip", "reason": f"unavailable:{error}"})
            record["degraded_checks"] = sorted(
                set(record.get("degraded_checks", [])) | {f"roundtrip:{error}"}
            )
            continue
        built.append((record, item, build_roundtrip(item, back)))

    recalls: dict[str, list[float]] = defaultdict(list)
    precisions: dict[str, list[float]] = defaultdict(list)
    for _, item, rt in built:
        for pair in rt.alignment.pairs:
            recalls[item.lang].append(pair.cov.recall)
            precisions[item.lang].append(pair.cov.precision)
    cutoffs = {
        lang: derive_cutoffs(recalls[lang], precisions[lang]) for lang in sorted(recalls)
    }
    fallback = derive_cutoffs([], [])

    for record, item, rt in built:
        lang_cutoffs = cutoffs.get(item.lang, fallback)
        existing = [_as_flag(flag) for flag in record["flags"]]
        corroborated = {flag.category for flag in existing if "text_length" in flag.detectors}
        new = roundtrip_flags(rt, lang_cutoffs, corroborated=corroborated)
        record["flags"] = [_serialize_flag(f) for f in combine_flags([existing, new])]
        record["checks_run"] = sorted(set(record["checks_run"]) | {"roundtrip"})
        record["back_translation"] = " ".join(rt.back)
        record["decisions"].append({
            "check": "roundtrip",
            "reason": (
                f"{len(rt.tgt_segs)} sentence(s) back-translated; cutoffs from "
                f"{lang_cutoffs.origin} ({lang_cutoffs.pairs} pairs)"
            ),
        })
    return cutoffs
