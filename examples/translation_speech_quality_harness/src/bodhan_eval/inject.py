import io
import random
import re
import wave

import numpy as np

from .models import Item, Label
from .spans import sentence_split


_MARKDOWN = ("**", "__", "# ", "- ", "|", "$")


def _label(category: str, severity: str, span, method: str, **extra) -> Label:
    return Label(category, severity, span, "injector", {"method": method, **extra})


def _pool_words(item: Item, pool: list[Item] | None, min_len: int = 3) -> list[str]:
    """Words of other items' translations in the same language (never authored by us)."""
    words: list[str] = []
    for other in pool or []:
        if other.lang == item.lang and other.id != item.id and other.translation:
            words.extend(w for w in other.translation.split() if len(w) >= min_len and w.isalpha())
    return sorted(set(words))


def _pool_sentences(item: Item, pool: list[Item] | None) -> list[str]:
    out: list[str] = []
    for other in pool or []:
        if other.lang == item.lang and other.id != item.id and other.translation:
            out.extend(seg.text for seg in sentence_split(other.translation, other.lang))
    return sorted(set(out))


def _digit_replacement(char: str, rng: random.Random) -> str:
    """A different digit from the same numeral block, so native digits stay native."""
    zero = ord(char) - int(char)  # int() understands every Unicode decimal digit
    candidates = [chr(zero + d) for d in range(10) if chr(zero + d) != char]
    return rng.choice(candidates)


def inject_text(
    item: Item,
    category: str,
    rng: random.Random,
    translate=None,
    pool: list[Item] | None = None,
) -> tuple[str, Label]:
    """Programmatic Indic error. Indic text is only ever re-used from real translations (the item's
    own, other items' of the same language, or Indic-Translate output); nothing is authored here.
    Label spans index the *changed* text; omissions are zero-width at the deletion point."""
    text = item.translation or item.source
    segs = sentence_split(text, item.lang)

    if category == "omission":
        if len(segs) >= 2:
            victim = rng.choice(segs)
            start, end = victim.span
            changed = (text[:start] + text[end:]).replace("  ", " ").strip()
            position = min(start, len(changed))
            return changed, _label(category, "major", (position, position), "whole_sentence_delete",
                                   removed_chars=end - start)
        words = text.split(" ")
        keep = max(1, int(len(words) * 0.65))
        changed = " ".join(words[:keep])
        return changed, _label(category, "major", (len(changed), len(changed)), "trailing_words_delete",
                               removed_chars=len(text) - len(changed))

    if category == "addition":
        extra = _pool_sentences(item, pool)
        inserted = rng.choice(extra) if extra else (segs[0].text if segs else text)
        changed = text.rstrip() + " " + inserted
        start = len(text.rstrip()) + 1
        return changed, _label(category, "minor", (start, len(changed)),
                               "other_item_sentence" if extra else "own_sentence_duplicate")

    if category == "mistranslation":
        perturbed = item.source
        for old, new in ((" is ", " is not "), (" before ", " after "),
                         (" increases ", " decreases "), (" no ", " ")):
            if old in perturbed:
                perturbed = perturbed.replace(old, new, 1)
                break
        if callable(translate) and perturbed != item.source:
            translated = translate(perturbed, item.lang)
            if isinstance(translated, str) and translated and translated != text:
                return translated, _label(category, "major", (0, len(translated)),
                                          "english_perturbation_retranslate")
        words = [(m.start(), m.end()) for m in re.finditer(r"\S{3,}", text)]
        substitutes = _pool_words(item, pool)
        if words and substitutes:
            start, end = rng.choice(words)
            replacement = rng.choice(substitutes)
            changed = text[:start] + replacement + text[end:]
            return changed, _label(category, "major", (start, start + len(replacement)),
                                   "cross_item_word_substitution")
        # Too little material to substitute: reverse the word order, a gross meaning change.
        tokens = text.split(" ")
        changed = " ".join(reversed(tokens))
        return changed, _label(category, "major", (0, len(changed)), "word_order_reversal")

    if category == "number":
        positions = [i for i, ch in enumerate(text) if ch.isdecimal()]
        if positions:
            position = rng.choice(positions)
            replacement = _digit_replacement(text[position], rng)
            changed = text[:position] + replacement + text[position + 1:]
            return changed, _label(category, "major", (position, position + 1), "number_digit_change")
        digits = [i for i, ch in enumerate(item.source) if ch.isdecimal()]
        if digits:  # source has a number the translation dropped; nothing to alter in the text
            return text, _label(category, "major", (len(text), len(text)), "number_absent_noop")
        changed = text.rstrip() + " 7"
        return changed, _label(category, "major", (len(text.rstrip()) + 1, len(changed)), "number_insert")

    if category == "term":
        tokens = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"\S{3,}", text)]
        counts: dict[str, int] = {}
        for token, _, _ in tokens:
            counts[token] = counts.get(token, 0) + 1
        repeated = [(t, s0, e0) for t, s0, e0 in tokens if counts[t] > 1]
        if repeated:
            token, start, end = repeated[-1]
            variant = token[:-1]
            changed = text[:start] + variant + text[end:]
            return changed, _label(category, "major", (start, start + len(variant)), "repeated_term_variant")
        substitutes = _pool_words(item, pool)
        if tokens and substitutes:
            token, start, end = rng.choice(tokens)
            replacement = rng.choice(substitutes)
            changed = text[:start] + replacement + text[end:]
            return changed, _label(category, "major", (start, start + len(replacement)), "cross_item_term")
        if tokens:
            token, start, end = tokens[0]
            changed = text[:start] + token[:-1] + text[end:]
            return changed, _label(category, "major", (start, start + len(token) - 1), "term_truncated")
        return text, _label(category, "major", (0, 0), "term_noop")

    if category == "format":
        for marker in _MARKDOWN:
            position = text.find(marker)
            if position >= 0:
                changed = text[:position] + text[position + len(marker):]
                return changed, _label(category, "major", (position, position), "markup_marker_removed")
        position = text.find(" ") + 1 if " " in text else 0
        changed = text[:position] + "**" + text[position:]
        return changed, _label(category, "major", (position, position + 2), "unbalanced_marker_inserted")

    if category == "language":
        changed = item.source if item.source else "untranslated"
        return changed, _label(category, "major", (0, len(changed)), "untranslated_source")

    raise ValueError(f"unknown text injector category: {category}")


def inject_speech(wav, category: str, rng: random.Random) -> tuple[object, Label]:
    if isinstance(wav, bytes):
        try:
            with wave.open(io.BytesIO(wav), "rb") as handle:
                sr = handle.getframerate()
                data = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").copy()
        except wave.Error:
            data = np.array([], dtype="<i2")
            sr = 24000
    elif hasattr(wav, "samples"):
        sr = wav.sr
        data = (wav.samples * 32767).astype("<i2")
    else:
        sr = 24000
        data = np.array(wav, dtype="<i2")

    length = len(data)
    if category == "speech_omission":
        cut = max(1, int(length * 0.2))
        changed = data[:-cut]
        span = (max(0.0, (length - cut) / sr), length / sr)
        return changed, Label(category, "major", None, "injector", {"method": "tail_truncation", "audio_span_s": span})

    if category == "repetition":
        segment = max(1, int(sr))
        start = rng.randrange(0, max(1, length - segment))
        changed = np.concatenate([data, data[start:start + segment]])
        span = ((length + start) / sr, (length + start + segment) / sr)
        return changed, Label(category, "minor", None, "injector", {"method": "duplicate_voiced_segment", "audio_span_s": span})

    if category == "garbled":
        changed = data.copy()
        if length:
            start = rng.randrange(0, length)
            end = min(length, start + max(1, int(sr)))
            changed[start:end] = np.random.default_rng(rng.randrange(2**32)).integers(-32768, 32767, end - start, dtype="<i2")
        span = (start / sr, end / sr) if length else (0.0, 0.0)
        return changed, Label(category, "major", None, "injector", {"method": "noise_burst", "audio_span_s": span})

    raise ValueError(f"unknown speech injector category: {category}")


def build_dataset(clean_items: list[Item], seed: int, error_rate: float = 0.5, translate=None) -> list[Item]:
    """Copy clean items and corrupt a seeded share of them, cycling the categories so every one
    is represented. Labels carry annotator ``injector``; the input items are not modified."""
    rng = random.Random(seed)
    categories = ["omission", "addition", "mistranslation", "number", "term", "format", "language"]
    order: list[str] = []
    built: list[Item] = []
    for item in clean_items:
        copy = Item(
            id=item.id, lang=item.lang, source=item.source, translation=item.translation,
            reference=item.reference, audio=item.audio, labels=[], raw=dict(item.raw),
        )
        if rng.random() < error_rate:
            if not order:
                order = categories[:]
                rng.shuffle(order)
            category = order.pop()
            changed, label = inject_text(copy, category, rng, translate=translate, pool=clean_items)
            copy.translation = changed
            copy.labels = [label]
        built.append(copy)
    return built
