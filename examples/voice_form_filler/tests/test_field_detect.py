import json

from conftest import RECIPE
from form_saathi.field_detect import align, clean_ocr_text, detect_fields, detect_language, ocr_lines, split_words
from form_saathi.ingest import load_path, prepare
from form_saathi.models import Box

SAMPLES = RECIPE / "sample_data"


def test_latex_and_html_from_ocr_are_cleaned():
    assert clean_ocr_text(r"4. Gender: $\quad \lfloor \text{Male} \quad \lfloor \text{Female}$") == "4. Gender: Male Female"
    cells = [c for c in clean_ocr_text("<table><tr><td>Sex:</td><td>Male</td></tr></table>").split("\n") if c]
    assert cells == ["Sex:", "Male"]


def test_duplicate_title_lines_are_dropped():
    ocr = {"blocks": [{"order": 0, "label": "Header", "bbox_xyxy": [0, 40, 100, 80], "text": "Savings Form"},
                      {"order": 1, "label": "Section-title", "bbox_xyxy": [0, 40, 100, 80], "text": "Savings Form"},
                      {"order": 2, "label": "List", "bbox_xyxy": [0, 100, 100, 200], "text": "Name:\n\nAge:"}]}
    lines, ys = ocr_lines(ocr)
    assert lines == ["Savings Form", "Name:", "Age:"]
    assert ys[1] < ys[2]


def test_language_detection_by_script():
    assert detect_language(["छात्र का नाम:", "पिता का नाम:"]) == "hi"
    assert detect_language(["Full Name:", "Age:"]) == "en"


def test_two_labels_on_one_line_are_split_by_width():
    segs = [Box(80, 0, 300, 20), Box(750, 0, 905, 20)]
    assert split_words("9. Nominee Name: Relationship:".split(), segs) == ["9. Nominee Name:", "Relationship:"]


def test_alignment_skips_noise_rows():
    rows = [[Box(80, 100, 420, 120)], [Box(80, 160, 90, 170)], [Box(80, 200, 300, 220)]]  # middle row = a speck
    pairs = align(["1. Full Name (in CAPITALS):", "5. Mobile Number:"], rows, [110, 210])
    assert [(r, idx) for r, idx, _ in pairs] == [(0, [0]), (2, [1])]


def test_bank_form_end_to_end_with_fake_ocr(fake):
    """Real OpenCV on the sample image; OCR replaced by the labels it would return (no network)."""
    from form_saathi.samples import ensure

    assert ensure("bank_account_form_en"), "no Latin font found to draw the sample form"
    truth = json.loads((SAMPLES / "bank_account_form_en.truth.json").read_text(encoding="utf-8"))
    labels = [f["label"] + ("" if f["kind"] == "signature" else ":") for f in truth["fields"]]
    labels[3] = "4. Gender: Male Female Other"
    labels[8:10] = [labels[8] + " " + labels[9]]  # OCR joins the two labels on that line
    ocr = {"blocks": [{"order": 0, "label": "Section-title", "bbox_xyxy": [400, 50, 840, 140],
                       "text": "BHARAT GRAMIN BANK\nSavings Account Opening Form"},
                      {"order": 1, "label": "List", "bbox_xyxy": [70, 200, 1100, 1320], "text": "\n\n".join(labels)}]}
    page, _ = prepare(load_path(SAMPLES / "bank_account_form_en.png")[0])
    schema = detect_fields(page, fake(ocr_result=ocr))
    got = {f.id: f for f in schema.fields}
    for f in truth["fields"]:
        assert f["id"] in got, f"missed {f['id']}"
        assert got[f["id"]].kind == f["kind"]
    assert len(got["date_of_birth"].regions) == 8
    assert [o.text for o in got["gender"].options] == ["Male", "Female", "Other"]
    assert len(got["address"].regions) == 2


def test_answers_printed_below_their_label():
    """'Pincode' over six boxes and 'Country' over a cell (as on PAN Form 49A); 'Day'/'Month' keep their own boxes."""
    from form_saathi.field_detect import _answer_below
    from form_saathi.regions import Structure

    pin = [Box(400 + 34 * i, 130, 434 + 34 * i, 164) for i in range(6)]
    day = [Box(80 + 34 * i, 230, 114 + 34 * i, 264) for i in range(2)]
    month = [Box(170 + 34 * i, 230, 204 + 34 * i, 264) for i in range(2)]
    st = Structure(squares=pin + day + month, cells=[Box(700, 130, 1000, 166)])
    h = 20
    kind, parts = _answer_below(Box(400, 100, 560, 120), h, st, set(), [Box(700, 100, 860, 120)])
    assert kind == "comb" and parts == pin
    kind, parts = _answer_below(Box(700, 100, 860, 120), h, st, set(), [Box(400, 100, 560, 120)])
    assert kind == "cell"
    month_label = Box(170, 200, 240, 220)
    kind, parts = _answer_below(Box(80, 200, 120, 220), h, st, set(), [month_label])
    assert kind == "comb" and parts == day  # stops where the boxes under 'Month' begin


def test_declarations_are_not_fields():
    from form_saathi.field_detect import _is_instruction

    assert _is_instruction("I hereby confirm and declare that:")
    assert _is_instruction("(c) I/We have read and understood the terms and conditions of the scheme and agree:")
    assert not _is_instruction("(a) Name:")
    assert not _is_instruction("Pincode / Zip code")
