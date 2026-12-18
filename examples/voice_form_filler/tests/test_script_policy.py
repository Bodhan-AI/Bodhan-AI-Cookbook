from form_saathi.script_policy import write_text


def test_names_are_transliterated_for_english_forms(fake):
    c = fake(transliterations={("சுனிதா தேவி", "roman"): "Sunitha Devi"})
    assert write_text("proper_noun", "சுனிதா தேவி", "ta", "en", c, uppercase=True) == "SUNITHA DEVI"
    assert write_text("proper_noun", "சுனிதா தேவி", "ta", "en", c) == "Sunitha Devi"
    assert not any(call[0] == "translate" for call in c.calls)


def test_names_cross_two_indic_scripts_via_roman(fake):
    c = fake(transliterations={("অনীতা মণ্ডল", "roman"): "Anita Mondal", ("Anita Mondal", "native"): "अनीता मंडल"})
    assert write_text("proper_noun", "অনীতা মণ্ডল", "bn", "hi", c) == "अनीता मंडल"


def test_descriptions_and_long_addresses_are_translated(fake):
    c = fake(translations={("விவசாயி", "en"): "farmer",
                           ("டுவெல்வ் காந்தி தெரு பந்தமல்லி", "en"): "twelve gandhi street bandhamalli"})
    assert write_text("description", "விவசாயி", "ta", "en", c) == "Farmer"
    assert write_text("address", "டுவெல்வ் காந்தி தெரு பந்தமல்லி", "ta", "en", c) == "12 Gandhi Street Bandhamalli"


def test_short_place_names_are_never_translated(fake):
    # 'கொட்டு' (a mishearing of Kottur) translates to "Knock"; a 1-2 word address is a place name
    c = fake(translations={("கொட்டூர்", "en"): "Knock"}, transliterations={("கொட்டூர்", "roman"): "Kottur"})
    assert write_text("address", "கொட்டூர்", "ta", "en", c) == "Kottur"


def test_same_language_is_written_as_spoken(fake):
    c = fake()
    assert write_text("proper_noun", "सुबोध मंडल", "hi", "hi", c) == "सुबोध मंडल"
    assert c.calls == []
