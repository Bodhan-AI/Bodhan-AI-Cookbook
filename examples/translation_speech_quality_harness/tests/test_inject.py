import random

from bodhan_eval.inject import build_dataset, inject_text
from bodhan_eval.models import Item

TEXT_CATEGORIES = ("omission", "addition", "mistranslation", "number", "term", "format", "language")


def test_inject_text_seeded_and_span_contains_change():
    item = Item(
        id="x",
        lang="hi",
        source="The price is 100 rupees.",
        translation="कीमत 100 रुपये है। यह दूसरा वाक्य है।",
    )
    for category in TEXT_CATEGORIES:
        first, label1 = inject_text(item, category, random.Random(7))
        second, label2 = inject_text(item, category, random.Random(7))
        assert first == second
        assert label1.span is not None
        if label1.span:
            assert 0 <= label1.span[0] <= label1.span[1] <= len(first)


def test_build_dataset_ratio_and_labels():
    clean = [
        Item(id=str(index), lang="hi", source=f"Source {index}", translation=f"अनुवाद {index}")
        for index in range(20)
    ]
    items = build_dataset(clean, seed=123, error_rate=0.5)
    assert len(items) == 20
    errored = sum(bool(item.labels) for item in items)
    assert 8 <= errored <= 12
    assert all(label.annotator == "injector" for item in items for label in item.labels)


def test_number_injection_changes_native_digits():
    item = Item(id="n", lang="hi", source="१२3", translation="१२3 रुपये")
    changed, label = inject_text(item, "number", random.Random(1))
    assert changed != item.translation
    assert label.extra["method"] == "number_digit_change"


def test_mistranslation_never_inserts_english_text():
    item = Item(
        id="m",
        lang="hi",
        source="The value increases before noon.",
        translation="मान दोपहर से पहले बढ़ता है।",
    )
    changed, label = inject_text(item, "mistranslation", random.Random(5))
    assert "wrong" not in changed
    assert label.extra["method"] in {"word_order_reversal", "english_perturbation_retranslate"}


def _clean_pool(lang="ta", n=14):
    texts = {
        "ta": "அரசு புதிய பாலத்தை திறந்தது. மக்கள் மிகவும் மகிழ்ச்சி அடைந்தனர். விலை 250 ரூபாய் ஆகும்.",
        "bn": "সরকার নতুন সেতু খুলেছে। মানুষ খুব খুশি হয়েছে। দাম ২৫০ টাকা।",
    }
    return [
        Item(id=f"p{i}", lang=lang, source="The government opened the new bridge. People were happy. Price 250.",
             translation=texts[lang].replace("250", str(250 + i)).replace("२५०", str(250 + i)))
        for i in range(n)
    ]


def test_injector_never_writes_indic_text_and_keeps_script():
    import re
    source = open(__import__("bodhan_eval.inject", fromlist=["x"]).__file__, encoding="utf-8").read()
    assert not re.search("[ऀ-෿]", source), "injector must not contain Indic literals"
    for lang, block in (("ta", "஀-௿"), ("bn", "ঀ-৿")):
        pool = _clean_pool(lang)
        for category in TEXT_CATEGORIES:
            if category == "language":
                continue
            for seed in range(5):
                changed, _ = inject_text(pool[0], category, random.Random(seed), pool=pool)
                stray = re.findall(rf"[^\s{block}0-9A-Za-z.,।*_#|$\-]", changed)
                assert not stray, (lang, category, stray)


def test_label_spans_index_the_changed_text():
    pool = _clean_pool("ta")
    for category in ("addition", "mistranslation", "term", "format", "number"):
        for seed in range(5):
            changed, label = inject_text(pool[0], category, random.Random(seed), pool=pool)
            start, end = label.span
            assert 0 <= start <= end <= len(changed), (category, seed)
            if category in {"addition", "mistranslation", "term", "number"}:
                assert end > start
                assert changed != pool[0].translation


def test_omission_removes_a_sentence_and_is_zero_width():
    pool = _clean_pool("ta")
    changed, label = inject_text(pool[0], "omission", random.Random(3), pool=pool)
    assert len(changed) < len(pool[0].translation)
    assert label.span[0] == label.span[1]


def test_single_sentence_omission_and_empty_pool_do_not_crash():
    item = Item(id="s", lang="ta", source="Short one.", translation="சிறிய ஒன்று இது")
    for category in TEXT_CATEGORIES:
        changed, label = inject_text(item, category, random.Random(0), pool=None)
        assert isinstance(changed, str) and label.annotator == "injector"


def test_native_digits_stay_native():
    pool = _clean_pool("bn")
    changed, label = inject_text(pool[0], "number", random.Random(2), pool=pool)
    start, end = label.span
    assert changed[start:end].isdecimal() and not changed[start:end].isascii()


def test_build_dataset_covers_every_category_and_is_deterministic():
    pool = _clean_pool("ta", 40)
    first = build_dataset(pool, seed=11, error_rate=0.7)
    second = build_dataset(pool, seed=11, error_rate=0.7)
    assert [i.translation for i in first] == [i.translation for i in second]
    seen = {label.type for item in first for label in item.labels}
    assert seen == set(TEXT_CATEGORIES)
    assert all(a.translation == b.translation for a, b in zip(pool, pool, strict=True))
