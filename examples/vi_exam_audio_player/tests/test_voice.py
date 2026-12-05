"""Offline tests for the voice command table and matcher (the same rule runs in the player)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import voice  # noqa: E402


def test_every_command_has_keys_and_questions_are_spoken_numbers():
    for lang in ("hi", "en"):
        table = voice.commands(lang)
        assert all(isinstance(keys, list) for keys in table.values())
        assert table["प्रश्न बारह" if lang == "hi" else "question twelve"] == ["g", "1", "2", "Enter"]
        assert table["विकल्प ख" if lang == "hi" else "option b"] == ["o", "b"]
    assert voice.commands("en")["question twenty five"] == ["g", "2", "5", "Enter"]  # no hyphen: the model has none
    assert voice.commands("en")["pause"] == []


def test_match_forgives_one_unknown_word_and_a_repeat():
    en, hi = voice.commands("en"), voice.commands("hi")
    assert voice.match("next question", en) == ["n"]
    assert voice.match("[unk] next question", en) == ["n"]  # a breath first
    assert voice.match("विकल्प विकल्प", hi) == ["o"]  # one word heard twice
    assert voice.match("[unk] [unk] next", en) is None  # ordinary speech that happens to contain a command word
    assert voice.match("", en) is None
    assert voice.match("next please", en) is None
