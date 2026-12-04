"""Round-trip (back-translation) comparison. Pure functions; the Bodhan calls live in roundtrip_stage.

Everything here compares English with English (the item's source against Indic-Translate's
back-translation of the item's translation), using token coverage only. No learned QE model.
"""

import re
from collections import Counter
from dataclasses import dataclass
from statistics import median

from ..config import CHECK_DEFAULTS, CHECK_THRESHOLDS
from ..models import Flag, Item
from ..spans import SegSpan, sentence_split

_STOPWORDS = frozenset(
    "a an the and or but if of to in on at by for with from as is are was were be been being "
    "it its this that these those he she they we you i his her their our your not no do does did "
    "has have had will would can could should may might so than then there which who whom".split()
)
_TOKEN = re.compile(r"\w+", re.UNICODE)


def content_tokens(text: str) -> list[str]:
    """Casefolded content tokens with a crude prefix stem; digits kept exact."""
    out: list[str] = []
    for token in _TOKEN.findall(text.casefold()):
        if token in _STOPWORDS:
            continue
        out.append(token if any(char.isdigit() for char in token) else token[:5])
    return out


@dataclass(frozen=True)
class Coverage:
    recall: float
    precision: float

    @property
    def f(self) -> float:
        total = self.recall + self.precision
        return 0.0 if total == 0 else 2 * self.recall * self.precision / total


def coverage(source: str, back: str) -> Coverage | None:
    """Recall of source content tokens in the back-translation, and the reverse.

    ``None`` when neither side has content tokens, so there is nothing to compare.
    """
    src, bak = content_tokens(source), content_tokens(back)
    if not src and not bak:
        return None
    if not src or not bak:
        return Coverage(0.0, 0.0)
    shared = sum((Counter(src) & Counter(bak)).values())
    return Coverage(shared / len(src), shared / len(bak))


@dataclass(frozen=True)
class Pair:
    src: int
    bt: int
    cov: Coverage


@dataclass(frozen=True)
class Alignment:
    pairs: list[Pair]
    unmatched_src: list[int]
    unmatched_bt: list[int]
    gap_pairs: list[tuple[int, int]]  # unmatched sentences paired inside the same gap


def align(src_sents: list[str], bt_sents: list[str]) -> Alignment:
    """Monotone alignment maximising sum(F - floor) over pairs; unaligned sentences cost 0."""
    floor = CHECK_THRESHOLDS["roundtrip_match_floor"]["value"]
    m, n = len(src_sents), len(bt_sents)
    covs: dict[tuple[int, int], Coverage | None] = {
        (i, j): coverage(src_sents[i], bt_sents[j]) for i in range(m) for j in range(n)
    }
    gain = [[0.0] * (n + 1) for _ in range(m + 1)]
    back: list[list[str]] = [[""] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            cov = covs[(i - 1, j - 1)]
            score = (cov.f - floor) if cov is not None and cov.f > floor else None
            best, move = gain[i - 1][j], "up"
            if gain[i][j - 1] > best:
                best, move = gain[i][j - 1], "left"
            if score is not None and gain[i - 1][j - 1] + score > best:
                best, move = gain[i - 1][j - 1] + score, "diag"
            gain[i][j], back[i][j] = best, move
    pairs: list[Pair] = []
    i, j = m, n
    while i > 0 and j > 0:
        move = back[i][j]
        if move == "diag":
            cov = covs[(i - 1, j - 1)]
            assert cov is not None
            pairs.append(Pair(i - 1, j - 1, cov))
            i, j = i - 1, j - 1
        elif move == "up":
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    matched_src = {p.src for p in pairs}
    matched_bt = {p.bt for p in pairs}
    unmatched_src = [k for k in range(m) if k not in matched_src]
    unmatched_bt = [k for k in range(n) if k not in matched_bt]
    # Unmatched sentences that sit between the same two anchors are a substituted meaning
    # (mistranslation), not a deletion plus an insertion.
    anchors_src = [-1] + [p.src for p in pairs] + [m]
    anchors_bt = [-1] + [p.bt for p in pairs] + [n]
    gap_pairs: list[tuple[int, int]] = []
    paired_src: set[int] = set()
    paired_bt: set[int] = set()
    for a in range(len(anchors_src) - 1):
        s_gap = [k for k in unmatched_src if anchors_src[a] < k < anchors_src[a + 1]]
        b_gap = [k for k in unmatched_bt if anchors_bt[a] < k < anchors_bt[a + 1]]
        for s_idx, b_idx in zip(s_gap, b_gap, strict=False):
            gap_pairs.append((s_idx, b_idx))
            paired_src.add(s_idx)
            paired_bt.add(b_idx)
    return Alignment(
        pairs=pairs,
        unmatched_src=[k for k in unmatched_src if k not in paired_src],
        unmatched_bt=[k for k in unmatched_bt if k not in paired_bt],
        gap_pairs=gap_pairs,
    )


@dataclass(frozen=True)
class Cutoffs:
    recall: float
    precision: float
    origin: str
    pairs: int


def _robust_cutoff(values: list[float]) -> float:
    centre = median(values)
    spread = max(
        median(abs(v - centre) for v in values),
        CHECK_THRESHOLDS["roundtrip_min_mad"]["value"],
    )
    cutoff = centre - CHECK_THRESHOLDS["roundtrip_mad_multiplier"]["value"] * spread
    return round(min(cutoff, CHECK_THRESHOLDS["roundtrip_cutoff_ceiling"]["value"]), 6)


def derive_cutoffs(recalls: list[float], precisions: list[float]) -> Cutoffs:
    """Per-language cutoffs from the run's own aligned pairs; documented default below the minimum."""
    default = CHECK_THRESHOLDS["roundtrip_default_cutoff"]["value"]
    if len(recalls) < int(CHECK_THRESHOLDS["roundtrip_min_pairs"]["value"]):
        return Cutoffs(default, default, "default_too_few_pairs", len(recalls))
    return Cutoffs(
        max(0.0, _robust_cutoff(recalls)),
        max(0.0, _robust_cutoff(precisions)),
        "run_median_mad",
        len(recalls),
    )


@dataclass(frozen=True)
class RoundTrip:
    """Back-translation of one item: per-sentence English for each translation sentence."""

    src_segs: list[SegSpan]
    tgt_segs: list[SegSpan]
    back: list[str]
    alignment: Alignment


def build_roundtrip(item: Item, back: list[str]) -> RoundTrip:
    src_segs = sentence_split(item.source, "en")
    tgt_segs = sentence_split(item.translation or "", item.lang)
    if len(back) != len(tgt_segs):
        raise ValueError("back-translation count does not match translation sentences")
    return RoundTrip(src_segs, tgt_segs, back, align([s.text for s in src_segs], back))


def _flag(category: str, severity: str, *, span, source_span, evidence, strength: float,
          corroborated: bool) -> Flag:
    overwhelming = strength <= CHECK_THRESHOLDS["roundtrip_overwhelming"]["value"]
    return Flag(
        category=category,
        severity=severity,
        modality="text",
        span=span,
        source_span=source_span,
        evidence={"detector": "back_translation", **evidence},
        detectors=["roundtrip"],
        confidence=CHECK_DEFAULTS["confidence"]["roundtrip"],
        suppressed_reason=None if (overwhelming or corroborated) else "single_noisy_signal",
    )


def roundtrip_flags(rt: RoundTrip, cutoffs: Cutoffs, *, corroborated: set[str] | None = None) -> list[Flag]:
    """Flags from one item's back-translation. Single-signal findings stay suppressed candidates
    unless the evidence is overwhelming or another detector flagged the same category."""
    corroborated = corroborated or set()
    flags: list[Flag] = []
    all_back = " ".join(rt.back)
    all_source = " ".join(seg.text for seg in rt.src_segs)
    # A sentence with no partner is only an omission/addition if its content is also absent from
    # the *whole* other side; otherwise the translation merely merged or split sentences.
    for k in rt.alignment.unmatched_src:
        cov = coverage(rt.src_segs[k].text, all_back)
        recall = cov.recall if cov is not None else 1.0
        if recall >= cutoffs.recall:
            continue
        flags.append(_flag(
            "omission", "major", span=None, source_span=rt.src_segs[k].span,
            evidence={"unmatched_source_sentence": k, "recall_in_whole_back_translation": round(recall, 6)},
            strength=recall, corroborated="omission" in corroborated,
        ))
    for k in rt.alignment.unmatched_bt:
        cov = coverage(all_source, rt.back[k])
        precision = cov.precision if cov is not None else 1.0
        if precision >= cutoffs.precision:
            continue
        flags.append(_flag(
            "addition", "minor", span=rt.tgt_segs[k].span, source_span=None,
            evidence={"unmatched_translation_sentence": k, "precision_in_whole_source": round(precision, 6)},
            strength=precision, corroborated="addition" in corroborated,
        ))
    for s_idx, b_idx in rt.alignment.gap_pairs:
        flags.append(_flag(
            "mistranslation", "major", span=rt.tgt_segs[b_idx].span,
            source_span=rt.src_segs[s_idx].span,
            evidence={"substituted_sentence": [s_idx, b_idx]},
            strength=(coverage(rt.src_segs[s_idx].text, rt.back[b_idx]) or Coverage(1.0, 1.0)).f,
            corroborated="mistranslation" in corroborated,
        ))
    for pair in rt.alignment.pairs:
        low_recall = pair.cov.recall < cutoffs.recall
        low_precision = pair.cov.precision < cutoffs.precision
        if not (low_recall or low_precision):
            continue
        category = "mistranslation" if (low_recall and low_precision) else (
            "omission" if low_recall else "addition"
        )
        flags.append(_flag(
            category, "major" if category != "addition" else "minor",
            span=rt.tgt_segs[pair.bt].span,
            source_span=rt.src_segs[pair.src].span,
            evidence={
                "recall": round(pair.cov.recall, 6),
                "precision": round(pair.cov.precision, 6),
                "cutoff_recall": cutoffs.recall,
                "cutoff_precision": cutoffs.precision,
                "cutoff_origin": cutoffs.origin,
            },
            strength=min(pair.cov.recall, pair.cov.precision) if category == "mistranslation"
            else (pair.cov.recall if category == "omission" else pair.cov.precision),
            corroborated=category in corroborated,
        ))
    return flags
