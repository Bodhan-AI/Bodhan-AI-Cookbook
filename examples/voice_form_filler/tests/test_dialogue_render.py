import numpy as np
from form_saathi.dialogue import Interview, join_wavs, question_en, trim_wav, wav_seconds
from form_saathi.models import Field, FormSchema, Option
from form_saathi.render import render
from PIL import Image


def schema():
    return FormSchema(width=600, height=300, form_language="en", text_height=20, fields=[
        Field("full_name", "1. Full Name (in CAPITALS)", "proper_noun", [10, 10, 200, 30], "line",
              regions=[[210, 0, 590, 30]], uppercase=True, label_en="1. Full Name (in CAPITALS)"),
        Field("gender", "Gender", "choice", [10, 60, 90, 80], "checkbox", label_en="Gender",
              options=[Option("Male", [100, 60, 120, 80], [125, 60, 170, 80]),
                       Option("Female", [200, 60, 220, 80], [225, 60, 290, 80])]),
        Field("pin_code", "PIN Code", "pincode", [10, 110, 100, 130], "comb", label_en="PIN Code",
              regions=[[110 + 30 * i, 105, 138 + 30 * i, 135] for i in range(6)]),
        Field("aadhaar", "Aadhaar Number", "sensitive", [10, 160, 150, 180], "comb", label_en="Aadhaar Number"),
    ])


def test_questions_hide_bracketed_hints():
    f = schema().fields[0]
    assert question_en(f) == "Please tell me the full name."
    assert question_en(schema().fields[1]) == "Gender: is it Male or Female?"


def test_interview_flow_and_sensitive_fields_are_not_asked(fake, wav):
    c = fake(heard=["சுனிதா தேவி", "பெண்", "சிக்ஸ் ஜீரோ டூ ஜீரோ ஜீரோ ஒன்"],
             transliterations={("சுனிதா தேவி", "roman"): "Sunitha Devi"},
             translations={("பெண்", "en"): "female",
                           ("சிக்ஸ் ஜீரோ டூ ஜீரோ ஜீரோ ஒன்", "en"): "six zero two zero zero one"})
    iv = Interview(schema(), "ta", "Anitha", c)
    assert [f.id for f in iv.queue] == ["full_name", "gender", "pin_code"]
    for expected in ("SUNITHA DEVI", "Female", "602001"):
        a = iv.hear(iv.current, wav())
        assert a.value == expected and a.problem is None
        iv.confirm(iv.current, True)
        iv.next()
    assert iv.done and iv.values() == {"full_name": "SUNITHA DEVI", "gender": "Female", "pin_code": "602001"}
    assert any("by hand" in s for s in iv.readback_sentences())


def test_render_puts_ink_in_the_right_places():
    page = Image.new("RGB", (600, 300), "white")
    out = np.asarray(render(page, schema(), {"full_name": "SUNITA DEVI", "gender": "Female", "pin_code": "602001"}))
    ink = out.sum(axis=2) < 600
    assert ink[0:30, 210:590].any()             # name on its line
    assert ink[60:80, 200:220].any()            # Female ticked
    assert not ink[60:80, 100:120].any()        # Male left empty
    assert all(ink[105:135, 110 + 30 * i:138 + 30 * i].any() for i in range(6))  # one digit per comb cell


def test_wav_helpers(wav):
    joined = join_wavs([wav(0.5), wav(0.5)])
    assert 1.0 < wav_seconds(joined) < 1.8
    assert wav_seconds(trim_wav(wav(40), seconds=25)) == 25
