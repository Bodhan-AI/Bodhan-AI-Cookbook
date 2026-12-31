"""Verbaliser cases: (input, language, exact expected speech). Inputs are taken from the four sample papers.
Transliteration is faked offline; the fake only knows these phrases, so a KeyError means an unexpected phrase
would have been sent to the API."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import verbalise as vb  # noqa: E402

FAKE_TRANSLIT = {"Power Sharing": "पावर शेयरिंग", "COVID": "कोविड", "India and the Contemporary World": "इंडिया एंड द कंटेम्पररी वर्ल्ड"}


def fake_translit(phrase):
    return FAKE_TRANSLIT[phrase]


def say(text, lang):
    return vb.speakable(text, lang, transliterate=fake_translit)


CASES = [
    # match-the-columns answers: Roman column labels, not genotypes
    ("B. 1-iv, 2-ii, 3-i, 4-iii", "en", "B. one with four, two with two, three with one, four with three"),
    ("Genotype ii", "en", "Genotype small i small i"),
    # numbers
    ("0", "hi", "शून्य"), ("7", "en", "seven"), ("19", "hi", "उन्नीस"), ("38", "hi", "अड़तीस"),
    ("79", "hi", "उन्यासी"), ("99", "hi", "निन्यानवे"), ("100", "hi", "एक सौ"), ("628", "hi", "छह सौ अट्ठाईस"),
    ("628", "en", "six hundred twenty-eight"), ("349", "en", "three hundred forty-nine"),
    ("150000", "hi", "एक लाख पचास हज़ार"), ("12500000", "hi", "एक करोड़ पच्चीस लाख"),
    ("0.80", "hi", "शून्य दशमलव आठ शून्य"), ("0.12", "en", "zero point one two"),
    # years vs quantities
    ("1920", "hi", "उन्नीस सौ बीस"), ("1815", "en", "eighteen fifteen"), ("1905", "en", "nineteen oh five"),
    ("1900", "en", "nineteen hundred"), ("2005", "hi", "दो हज़ार पाँच"), ("2005", "en", "two thousand five"),
    ("1500 W", "hi", "एक हज़ार पाँच सौ वाट"), ("19वीं सदी", "hi", "उन्नीस वीं सदी"),
    # units
    ("26 cm", "en", "twenty-six centimetre"), ("240 V", "hi", "दो सौ चालीस वोल्ट"), ("240V", "en", "two hundred forty volt"),
    ("10 A", "en", "ten ampere"), ("8 Ω", "hi", "आठ ओम"), ("1.2 kW", "en", "one point two kilowatt"),
    ("2 mL", "hi", "दो मिलीलीटर"), ("59%", "hi", "उनसठ प्रतिशत"), ("12 ohm", "en", "twelve ohm"),
    # chemistry
    ("H2SO4", "en", "H two S O four"), ("H2SO4", "hi", "एच टू एस ओ फ़ोर"), ("NaOH", "hi", "एन ए ओ एच"),
    ("Fe2O3(s)", "en", "F E two O three solid"), ("2C4H10(g)", "hi", "दो सी फ़ोर एच टेन गैस"),
    ("$\\text{H}_2\\text{SO}_4$", "hi", "एच टू एस ओ फ़ोर"), ("$C_xH_y$", "en", "C X H Y"),
    ("ZnO + C → Zn + CO", "en", "Z N O plus C gives Z N plus CO"),
    ("ZnCO$_3$ $\\xrightarrow{\\text{heat}}$ ZnO", "en", "Z N C O three on heating gives Z N O"),
    ("He said", "en", "He said"),
    # genetics
    ("BB X bb", "en", "capital B capital B cross small b small b"), ("RRyy", "hi", "बड़ा आर बड़ा आर छोटा वाई छोटा वाई"),
    # maths and symbols
    ("$\\frac{1}{f} = \\frac{1}{v} + \\frac{1}{u}$", "en", "one over f equals one over v plus one over u"),
    ("$v = \\infty$", "hi", "वी बराबर अनंत"), ("x² + 5x + 6 = 0", "hi", "एक्स का वर्ग धन पाँच एक्स धन छह बराबर शून्य"),
    ("p =1 और q=3", "hi", "पी बराबर एक और क्यू बराबर तीन"), ("3/4", "hi", "तीन बटा चार"),
    ("A | B", "en", "A, B"), ("Fill in the ______", "en", "Fill in the blank"),
    # roman numerals and letters
    ("(ii) Ozone is a deadly poison.", "en", "(two) Ozone is a deadly poison."),
    ("Statement II is true", "en", "Statement two is true"), ("(क) i और iii", "hi", "(क) एक और तीन"),
    ("परख नली ‘P’", "hi", "परख नली ‘पी’"),
    # capitals, acronyms, English inside Hindi
    ("GEOGRAPHY (20 marks)", "en", "geography (twenty marks)"), ("Source: NCERT", "en", "Source: N C E R T"),
    ("NCERT की पुस्तक", "hi", "एन सी ई आर टी की पुस्तक"), ("Power Sharing अध्याय", "hi", "पावर शेयरिंग अध्याय"),
    ("COVID-19 महामारी", "hi", "कोविड- उन्नीस महामारी"), ("Source-India and the Contemporary World-II", "hi", "स्रोत-इंडिया एंड द कंटेम्पररी वर्ल्ड-दो"),
    ("स्रोत:- thehindu.com/sci-tech/energy", "hi", "स्रोत:- वेबसाइट लिंक"),
]


@pytest.mark.parametrize("text,lang,expected", CASES)
def test_case(text, lang, expected):
    spoken, unhandled = say(text, lang)
    assert spoken == expected
    assert unhandled == []


def test_unreadable_latex_is_announced_and_logged():
    spoken, unhandled = say("मान $\\sqrt{2}$ है", "hi")
    assert "पढ़ा नहीं जा सका" in spoken
    assert unhandled


def test_hindi_output_has_no_latin_letters_left():
    spoken, _ = vb.speakable("Fe2O3(s) + 2Al(s) → Al2O3(s) + p Fe(l) + ऊष्मा, NCERT", "hi", transliterate=lambda s: "अंग्रेज़ी")
    assert not any("a" <= c.lower() <= "z" for c in spoken)


def test_single_element_and_letter_coefficient():
    assert say("Zn + CO", "hi")[0] == "ज़ेड एन धन सी ओ"
    assert say("8CO2(g)+ qH2O(g)", "hi")[0] == "आठ सी ओ टू गैस धन क्यू एच टू ओ गैस"


def test_wrong_script_transliteration_falls_back_word_by_word_then_logs():
    answers = {"Power Sharing": "ক্ষমতা ভাগাভাগি", "Power": "पावर", "Sharing": "शेयरिंग", "Odd": "Odd"}
    assert vb.speakable("Power Sharing अध्याय", "hi", transliterate=answers.get) == ("पावर शेयरिंग अध्याय", [])
    spoken, problems = vb.speakable("Odd शब्द", "hi", transliterate=answers.get)
    assert spoken == "Odd शब्द" and problems == ["no Devanagari transliteration for 'Odd'"]


def test_sub_part_label_is_a_part_not_a_decimal():
    assert say("8.1. Explain the main reason.", "en")[0] == "Part one. Explain the main reason."
    assert say("8.2. कार्य स्पष्ट कीजिए", "hi")[0] == "भाग दो. कार्य स्पष्ट कीजिए"
