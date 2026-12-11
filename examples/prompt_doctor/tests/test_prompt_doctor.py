"""Tests for the parts of Prompt Doctor that do not need the API."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prompt_doctor import entity_found, fix_prompt, normalize, similarity, split_for_speak  # noqa: E402


def test_normalize_folds_indic_digits_and_spacing():
    assert normalize("4,250 रुपये") == normalize("4250रुपये")
    assert normalize("डी एल ८८२३१") == normalize("डीएल88231")
    assert normalize("டிசம்பர் ௧௫") == normalize("டிசம்பர்15")


def test_entity_found_accepts_any_declared_spelling():
    heard = "आपका लोन आई डी डी एल आठ आठ दो तीन एक है"
    assert entity_found(heard, ["88231", "आठ आठ दो तीन एक"])
    assert not entity_found(heard, ["88232", "नौ नौ"])


def test_entity_found_ignores_empty_forms():
    assert not entity_found("anything", ["", "   "])


def test_english_words_do_not_match_a_native_word_form():
    # The defect this recipe exists for: the voice said the amount in English inside a Hindi sentence.
    heard = "आपका ई एम आई फोर थाउज़ेंड टू हंड्रेड एंड फिफ्टी रुपये"
    assert not entity_found(heard, ["4250", "चार हज़ार दो सौ पचास"])


def test_similarity_is_high_for_a_clean_round_trip():
    text = "नमस्ते, आपका ईएमआई चार हज़ार रुपये देय है।"
    assert similarity(text, text) == 1.0
    assert similarity(text, "नमस्ते आपका ईएमआई देय है") < 1.0


def test_split_for_speak_keeps_short_prompts_whole():
    assert split_for_speak("छोटा वाक्य।") == ["छोटा वाक्य।"]


def test_split_for_speak_splits_long_prompts_on_sentences():
    sentence = "यह एक लंबा वाक्य है जिसे बोलने में समय लगेगा। "
    parts = split_for_speak(sentence * 6)
    assert len(parts) > 1
    assert all(len(part) <= 220 for part in parts)


def test_fix_prompt_spaces_identifiers_so_they_are_read_digit_by_digit():
    prompt = {"text": "आपका लोन आईडी DL-88231 है।"}
    text, notes = fix_prompt(prompt)
    assert "D L 8 8 2 3 1" in text
    assert any("digit by digit" in note for note in notes)


def test_fix_prompt_flags_remaining_digits():
    _, notes = fix_prompt({"text": "आपका ईएमआई 4,250 रुपये देय है।"})
    assert any("write amounts and dates as words" in note for note in notes)
