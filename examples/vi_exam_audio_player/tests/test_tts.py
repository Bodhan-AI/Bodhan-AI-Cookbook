"""Offline tests for the TTS stage: chunking, item splitting, headers and WAV joining. No API calls."""

import io
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tts  # noqa: E402


def wav(seconds: float, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\1\0" * int(rate * seconds))
    return buf.getvalue()


def test_chunks_stay_under_the_limit_and_keep_every_word():
    text = "पहला वाक्य यहाँ है। " * 30 + "एक, बहुत, लंबा, वाक्य, " * 20 + "x" * 450
    parts = tts.chunks(text, limit=200)
    assert all(len(p) <= 200 for p in parts)
    assert "".join(parts).replace(" ", "") == text.replace(" ", "")


def test_short_text_is_one_chunk():
    assert tts.chunks("Question one.") == ["Question one."]


def test_lines_join_into_sentences_and_items_get_pauses():
    lines = ["सिल्क रूट पूर्व-आधुनिक काल के", "जीवंत व्यापार का उदाहरण था।", "(क) काली मिट्टी", "(ख) लाल मिट्टी", "अथवा", "दूसरा विकल्प"]
    assert tts.segments(lines) == [
        ("सिल्क रूट पूर्व-आधुनिक काल के जीवंत व्यापार का उदाहरण था।", 700, 0, 1),
        ("(क) काली मिट्टी", 350, 2, 2), ("(ख) लाल मिट्टी", 350, 3, 3), ("अथवा", 600, 4, 4), ("दूसरा विकल्प", 600, 5, 5)]


def test_headers_announce_number_and_marks_or_their_absence():
    assert tts.header(14, 5, "hi") == "प्रश्न चौदह। पाँच अंक।"
    assert tts.header(1, 1, "en") == "Question one. one mark."
    assert "could not be read" in tts.header(25, None, "en")


def test_stitch_adds_the_pauses(tmp_path):
    seconds, starts = tts.stitch([(wav(1.0), 0), (wav(0.5), 500)], tmp_path / "q.wav")
    assert seconds == 2.0 and starts == [0.0, 1.5]
    with wave.open(str(tmp_path / "q.wav")) as w:
        assert w.getnframes() == 48000


def test_for_voice_keeps_what_indic_speak_drops():
    assert tts.for_voice("C. (three), (four), (five)", "en", True) == "Option C: three, four, five"
    assert tts.for_voice("क. (एक) (दो) (तीन)", "hi", True) == "विकल्प क: एक, दो, तीन"
    assert tts.for_voice("(ख) “कोयला” कथन का विश्लेषण कीजिए।", "hi", False) == "भाग ख: “कोयला” कथन का विश्लेषण कीजिए।"
    assert tts.for_voice("seeds (capital R small y) were crossed.", "en", False) == "seeds, capital R small y, were crossed."
    assert tts.for_voice("OR", "en", False) == "Or, the other choice:"
    assert tts.for_voice("Assertion (A): x", "en", True) == "Assertion, A: x"


def test_for_voice_part_letters_and_answer_lines():
    # "Part C" is read "Part one hundred"; lowercase is read as the letter. Options stay capital.
    assert tts.for_voice("C. Which substance?", "en", False) == "Part c: Which substance?"
    assert tts.for_voice("(d) Explain.", "en", False) == "Part d: Explain."
    assert tts.for_voice("c. Workers", "en", True) == "Option C: Workers"
    assert tts.for_voice("Which substance? - - - - - - - -", "en", False) == "Which substance?"
    assert tts.for_voice("The ______ is red.", "en", False) == "The blank is red."
    assert tts.for_voice("जब ______ हुआ।", "hi", False) == "जब रिक्त स्थान हुआ।"
    assert tts.for_voice("अल्प रोजगार तब पैदा होता है जब-", "hi", False) == "अल्प रोजगार तब पैदा होता है जब"
    assert tts.plan("Question one.", ["- - - - - - -"], "en") == [("Question one.", 0, None)]
    said = tts.plan("Question one.", ["Read this", "line.", "A. x"], "en", options=True)
    assert [c for _, _, c in said] == [None, (0, 1), (2, 2)]
