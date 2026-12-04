import pytest
from bodhan_eval.budget import Budget
from bodhan_eval.checks.roundtrip import (
    Cutoffs,
    align,
    build_roundtrip,
    content_tokens,
    coverage,
    derive_cutoffs,
    roundtrip_flags,
)
from bodhan_eval.client.bodhan import TranslateResult
from bodhan_eval.client.errors import BodhanAPIError, BudgetExhausted
from bodhan_eval.models import Item
from bodhan_eval.roundtrip_stage import run_roundtrip_stage

LOOSE = Cutoffs(recall=0.5, precision=0.5, origin="test", pairs=99)


def _item(source: str, translation: str = "वाक्य एक। वाक्य दो। वाक्य तीन।", lang: str = "hi") -> Item:
    return Item(id="i", lang=lang, source=source, translation=translation)


def test_content_tokens_drop_stopwords_stem_and_keep_numbers():
    assert content_tokens("The Committee approved 1,500 proposals") == ["commi", "appro", "1", "500", "propo"]


def test_coverage_edges():
    assert coverage("", "") is None
    assert coverage("the of and", "a an") is None  # no content tokens at all
    zero = coverage("tax rises", "")
    assert (zero.recall, zero.precision, zero.f) == (0.0, 0.0, 0.0)
    same = coverage("tax rises sharply", "Tax rises sharply!")
    assert (same.recall, same.precision) == (1.0, 1.0)


def test_identical_text_aligns_without_findings():
    src = ["The minister arrived early.", "He opened the new bridge."]
    alignment = align(src, list(src))
    assert [(p.src, p.bt) for p in alignment.pairs] == [(0, 0), (1, 1)]
    assert not alignment.unmatched_src and not alignment.unmatched_bt and not alignment.gap_pairs


def test_dropped_sentence_is_unmatched_source():
    src = ["The minister arrived early.", "Rainfall damaged the harvest badly.", "He opened the new bridge."]
    back = ["The minister arrived early.", "He opened the new bridge."]
    alignment = align(src, back)
    assert alignment.unmatched_src == [1]
    assert alignment.unmatched_bt == []


def test_extra_sentence_is_unmatched_back_translation():
    src = ["The minister arrived early."]
    back = ["The minister arrived early.", "Sharks migrate across several oceans."]
    alignment = align(src, back)
    assert alignment.unmatched_bt == [1]


def test_substituted_sentence_pairs_inside_gap_as_mistranslation():
    src = ["The minister arrived early.", "Rainfall damaged the harvest badly.", "He opened the new bridge."]
    back = ["The minister arrived early.", "Sharks migrate across several oceans.", "He opened the new bridge."]
    alignment = align(src, back)
    assert alignment.gap_pairs == [(1, 1)]
    assert not alignment.unmatched_src and not alignment.unmatched_bt


def test_flags_omission_and_unsuppressed_when_overwhelming():
    item = _item("The minister arrived early. Rainfall damaged the harvest badly.", "वाक्य एक। वाक्य दो।")
    rt = build_roundtrip(item, ["The minister arrived early.", "Zebra quartz."])
    flags = roundtrip_flags(rt, LOOSE)
    assert {f.category for f in flags} <= {"mistranslation", "omission", "addition"}
    assert flags and all(f.detectors == ["roundtrip"] for f in flags)
    assert all(f.modality == "text" for f in flags)


def test_single_signal_stays_suppressed_unless_corroborated():
    item = _item("The big old minister arrived early today.", "वाक्य एक।")
    rt = build_roundtrip(item, ["The minister arrived."])
    cutoffs = Cutoffs(recall=0.9, precision=0.1, origin="test", pairs=99)
    plain = roundtrip_flags(rt, cutoffs)
    assert [f.category for f in plain] == ["omission"]
    assert plain[0].suppressed_reason == "single_noisy_signal"
    corroborated = roundtrip_flags(rt, cutoffs, corroborated={"omission"})
    assert corroborated[0].suppressed_reason is None


def test_merged_sentences_are_not_reported_as_omission():
    item = _item("The minister arrived early. He opened the new bridge.", "वाक्य एक और दो।")
    rt = build_roundtrip(item, ["The minister arrived early and he opened the new bridge."])
    assert roundtrip_flags(rt, LOOSE) == []


def test_clean_pair_has_no_flags():
    item = _item("The minister arrived early.", "वाक्य एक।")
    rt = build_roundtrip(item, ["The minister arrived early."])
    assert roundtrip_flags(rt, LOOSE) == []


def test_build_roundtrip_rejects_count_mismatch():
    with pytest.raises(ValueError):
        build_roundtrip(_item("One. Two."), ["only one back-translation"])


def test_cutoffs_use_defaults_when_few_pairs_and_run_stats_otherwise():
    few = derive_cutoffs([0.9] * 3, [0.9] * 3)
    assert few.origin == "default_too_few_pairs" and few.recall == 0.35
    many = derive_cutoffs([0.9, 0.85, 0.95, 0.9, 0.88, 0.92, 0.9, 0.91], [0.8] * 8)
    assert many.origin == "run_median_mad"
    assert 0.0 <= many.recall <= 0.6  # ceiling applies
    assert many.precision <= 0.6


class FakeTranslator:
    def __init__(self, mapping=None, error=None):
        self.mapping = mapping or {}
        self.error = error
        self.calls: list[str] = []

    async def translate(self, text, target_language, *, script="native", max_output_tokens=None):
        assert target_language == "en"
        self.calls.append(text)
        if self.error is not None:
            raise self.error
        return TranslateResult(self.mapping.get(text, "unknown words"), False, {})


def _record(item: Item) -> dict:
    return {
        "id": item.id, "lang": item.lang, "terminal_state": "scored", "checks_run": [],
        "flags": [], "decisions": [], "failed_checks": [], "skipped_reason": None,
    }


def _stage_items():
    items = []
    mapping = {}
    for index in range(10):
        item = Item(id=f"s{index}", lang="hi", source=f"The minister number{index} opened the bridge.",
                    translation=f"अनुवाद{index}।")
        mapping[f"अनुवाद{index}।"] = f"The minister number{index} opened the bridge."
        items.append(item)
    return items, mapping


@pytest.mark.asyncio
async def test_stage_clean_run_adds_no_flags_and_is_deterministic():
    items, mapping = _stage_items()
    runs = []
    for _ in range(2):
        records = [_record(i) for i in items]
        cutoffs = await run_roundtrip_stage(items, records, FakeTranslator(mapping), Budget(max_inr=10))
        runs.append(records)
        assert cutoffs["hi"].origin == "run_median_mad"
    assert runs[0] == runs[1]
    assert all(not r["flags"] and "roundtrip" in r["checks_run"] for r in runs[0])
    assert runs[0][0]["back_translation"].startswith("The minister")


@pytest.mark.asyncio
async def test_stage_flags_the_corrupted_item_only():
    items, mapping = _stage_items()
    mapping["अनुवाद3।"] = "Zebras quartz volcano."
    records = [_record(i) for i in items]
    await run_roundtrip_stage(items, records, FakeTranslator(mapping), Budget(max_inr=10))
    flagged = [r["id"] for r in records if r["flags"]]
    assert flagged == ["s3"]
    assert records[3]["flags"][0]["suppressed_reason"] is None  # overwhelming evidence


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error, expected",
    [
        (BodhanAPIError(500, "boom", "server_error"), "roundtrip:api_error:500:server_error"),
        (BudgetExhausted(429, "out of credit", "x"), "roundtrip:provider_credit_exhausted"),
    ],
)
async def test_stage_api_failure_degrades_but_keeps_item_scored(error, expected):
    items, _ = _stage_items()
    records = [_record(i) for i in items]
    await run_roundtrip_stage(items, records, FakeTranslator(error=error), Budget(max_inr=10))
    assert all(r["terminal_state"] == "scored" for r in records)
    assert all(expected in r["degraded_checks"] for r in records)


@pytest.mark.asyncio
async def test_stage_respects_budget_cap_and_records_skip():
    items, mapping = _stage_items()
    budget = Budget(max_inr=0.0)
    records = [_record(i) for i in items]
    translator = FakeTranslator(mapping)
    await run_roundtrip_stage(items, records, translator, budget)
    assert translator.calls == []
    assert budget.skips and budget.skips[0]["reason"] == "roundtrip_budget_limit"
    assert all("roundtrip:budget_limit" in r["degraded_checks"] for r in records)


@pytest.mark.asyncio
async def test_stage_disabled_or_unconfigured_never_calls_and_marks_degraded():
    items, _ = _stage_items()
    for enabled, client, reason in ((False, FakeTranslator(), "roundtrip_disabled"), (True, None, "roundtrip_not_configured")):
        records = [_record(i) for i in items]
        await run_roundtrip_stage(items, records, client, Budget(max_inr=1), enabled=enabled)
        assert all(reason in r["degraded_checks"] for r in records)
        if client is not None:
            assert client.calls == []


@pytest.mark.asyncio
async def test_stage_skips_non_scored_and_empty_translations():
    items = [Item("a", "hi", "Source text.", None), Item("b", "hi", "Other.", "   ")]
    records = [_record(i) for i in items]
    translator = FakeTranslator()
    await run_roundtrip_stage(items, records, translator, Budget(max_inr=1))
    assert translator.calls == []


def _simulate(noise: float, seed: int, n: int = 80) -> tuple[float, float]:
    """Property check on synthetic English (not the demo data, so nothing is tuned to it):
    faithful back-translations carry token noise; corrupted ones lose, replace or gain content."""
    import random

    rng = random.Random(seed)
    vocab = [f"word{index:03d}x" for index in range(300)]
    rows = []
    for index in range(n):
        words = [rng.choice(vocab) for _ in range(rng.randint(10, 25))]
        item = Item(id=f"s{index}", lang="hi", source=" ".join(words) + ".", translation="वाक्य।")
        kind = "clean" if rng.random() < 0.5 else rng.choice(["omit", "subst", "add"])

        def noisy(tokens):
            return [rng.choice(vocab) if rng.random() < noise else token for token in tokens]

        if kind == "clean":
            back = noisy(words)
        elif kind == "omit":
            back = noisy(words[: int(len(words) * 0.6)])
        elif kind == "subst":
            back = [rng.choice(vocab) for _ in words]
        else:
            back = noisy(words + [rng.choice(vocab) for _ in range(len(words) // 2)])
        rows.append((item, build_roundtrip(item, [" ".join(back) + "."]), kind))
    recalls = [p.cov.recall for _, rt, _ in rows for p in rt.alignment.pairs]
    precisions = [p.cov.precision for _, rt, _ in rows for p in rt.alignment.pairs]
    cutoffs = derive_cutoffs(recalls, precisions)
    flagged = {kind: [bool(roundtrip_flags(rt, cutoffs)) for _, rt, k in rows if k == kind]
               for kind in ("clean", "omit", "subst", "add")}
    clean_rate = sum(flagged["clean"]) / max(1, len(flagged["clean"]))
    bad = [flag for kind in ("omit", "subst", "add") for flag in flagged[kind]]
    return clean_rate, sum(bad) / max(1, len(bad))


@pytest.mark.parametrize("noise", [0.0, 0.1, 0.2])
def test_cutoffs_keep_false_alarms_low_and_still_catch_gross_errors(noise):
    results = [_simulate(noise, seed) for seed in range(10)]
    false_alarm = sum(r[0] for r in results) / len(results)
    detection = sum(r[1] for r in results) / len(results)
    assert false_alarm <= 0.10
    assert detection >= 0.45
