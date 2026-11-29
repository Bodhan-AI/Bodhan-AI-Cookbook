from form_saathi.indic_numbers import roman_numbers_to_english
from form_saathi.normalize import (
    _tokens,
    digit_string,
    looks_garbled,
    match_option,
    normalise_answer,
    parse_date,
    to_ascii_digits,
    validate,
    words_to_number,
    yes_no,
)


def test_indic_digits_become_ascii():
    assert to_ascii_digits("௧௨ / १२ / ১২") == "12 / 12 / 12"


def test_dates_in_many_shapes():
    assert parse_date("15/8/1990") == "15/08/1990"
    assert parse_date("15 August 1990") == "15/08/1990"
    assert parse_date("August fifteenth nineteen ninety") == "15/08/1990"
    assert parse_date("second of March, two thousand and nine") == "02/03/2009"
    assert parse_date("௧௫-௦௮-௧௯௯௦") == "15/08/1990"
    assert parse_date("31/02") is None


def test_numbers_and_digit_strings():
    assert words_to_number(_tokens("eighty-five thousand")) == 85000
    assert words_to_number(_tokens("six lakh two thousand and one")) == 602001
    assert words_to_number(_tokens("the tenth")) == 10
    assert digit_string("nine eight seven six five four double three two one") == "9876543321"


def test_hindi_number_words_via_transliteration():
    assert roman_numbers_to_english("Pachasi hajar") == "85 thousand"
    assert roman_numbers_to_english("Do march do hazar nau") == "2 march 2 thousand 9"
    assert roman_numbers_to_english("Saat lakh bayalis hazar ek sau taintis") == "7 lakh 42 thousand 1 hundred 33"
    # English number words spelled in Devanagari are not Hindi: strict mode hands them to translation
    assert roman_numbers_to_english("Siks laikh tu thauzend end van", strict=True) is None


def test_number_answer_avoids_translation_errors(fake):
    # indic-translate renders 'पचासी हज़ार' as "fifty thousand"; the roman route must win
    c = fake(translations={("पचासी हज़ार", "en"): "fifty thousand"},
             transliterations={("पचासी हज़ार", "roman"): "Pachasi hajar"})
    assert normalise_answer("number", "पचासी हज़ार", "hi", "hi", c) == "85000"


def test_pin_spoken_as_a_whole_number(fake):
    heard = "சிக்ஸ் லேக் டூ தௌசண்ட் அண்ட் ஒன்"
    c = fake(translations={(heard, "en"): "six lake two thousand and one"})
    assert normalise_answer("pincode", heard, "ta", "en", c) == "602001"


def test_phone_spoken_digit_by_digit(fake):
    heard = "நைன் எய்ட் செவன் சிக்ஸ் ஃபைவ் ஃபோர் த்ரீ டூ ஒன் ஜீரோ"
    c = fake(translations={(heard, "en"): "nine eight seven six five four three two one zero"})
    assert normalise_answer("phone", heard, "ta", "en", c) == "9876543210"
    assert validate("phone", "9876543210") is None
    assert validate("phone", "12345") is not None


def test_yes_no_in_indic_scripts():
    assert yes_no("ஆமாம்") is True
    assert yes_no("हाँ सही है।") is True
    assert yes_no("নাহ, না") is False
    assert yes_no("नहीं, गलत है") is False
    assert yes_no("maybe") is None


def test_option_matching_tolerates_mishearing(fake):
    c = fake(translations={("Female", "ta"): "பெண்", ("Male", "ta"): "ஆண்", ("Other", "ta"): "மற்றவை",
                           ("பென்", "en"): "Ben"})
    assert match_option("பென்", ["Male", "Female", "Other"], "ta", c) == "Female"
    assert match_option("महिला", ["पुरुष", "महिला"], "hi", c) == "महिला"


def test_garbled_transcripts_are_rejected(fake):
    junk = "ୄ" * 200
    assert looks_garbled(junk)
    assert normalise_answer("pincode", junk, "ta", "en", fake()) == ""
    assert not looks_garbled("சுனிதா தேவி")
