"""Offline tests for the structure parser, one per rule, using lines shaped like the real papers."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import structure as st  # noqa: E402

INSTRUCTIONS = ["Maximum Marks: 80", "1. There are 3 questions in the Question paper.", "2. All questions are compulsory."]


def parse(*body):
    return st.parse([*INSTRUCTIONS, "SECTION A", *body])


def test_instructions_are_not_questions_and_totals_are_read():
    paper = parse("1. Which is right?", "A. x", "B. y", "C. z", "D. w", "1")
    assert [q.number for q in paper.questions()] == [1]
    assert paper.stated_questions == 3 and paper.stated_marks == 80
    assert paper.questions()[0].options == ["A. x", "B. y", "C. z", "D. w"]


def test_only_the_next_number_starts_a_question():
    paper = parse("1. Match the columns", "1.A-4, B-1", "2.A-2, B-4", "1", "3. Not yet: 2 is expected", "2. Real question 2")
    assert [q.number for q in paper.questions()] == [1, 2]
    assert "3. Not yet: 2 is expected" in paper.questions()[0].lines


def test_lone_number_is_marks_up_to_5_and_a_question_above():
    paper = st.parse([*INSTRUCTIONS, "SECTION A", *[f"{n}. Q{n}" for n in range(1, 6)], "6", "1", "7", "Text of seven 2"])
    assert [q.number for q in paper.questions()] == [1, 2, 3, 4, 5, 6, 7]
    assert paper.questions()[5].marks == 1 and paper.questions()[6].marks == 2


def test_hyphenated_line_break_is_not_a_question():
    paper = parse("1. Read about कोविड-", "2 महामारी and answer 1", "2. Next")
    assert [q.number for q in paper.questions()] == [1, 2]


def test_marks_trailing_bare_explicit_heading_and_latex():
    lines = st._block_lines("1. सिल्क रूट … उदाहरण 2\n$$ \\mathbf{1} $$")
    assert lines == ["1. सिल्क रूट … उदाहरण 2", "1"]
    paper = parse("1. Explain the cause- 3", "2. Read the text:(4)", "2.1. Part", "1", "2.2. Part", "3",
                  "MAP SKILL-BASED QUESTION (3 marks)", "3. Locate on the map", "1", "2")
    assert [q.marks for q in paper.questions()] == [3, 4, 3]


def test_number_alone_takes_marks_from_next_line():
    paper = parse("1.", "तनु अम्ल के साथ ऑक्साइड की 1", "प्रतिक्रियाओं के बारे में")
    assert paper.questions()[0].marks == 1
    assert paper.questions()[0].lines[0] == "तनु अम्ल के साथ ऑक्साइड की"


def test_internal_choice_stays_in_one_question():
    paper = parse("1A. Explain the statement.", "2", "OR", "1B. Explain the other one.", "2. Next")
    q1 = paper.questions()[0]
    assert q1.marks == 2 and q1.lines == ["Explain the statement.", "OR", "Explain the other one."]


def test_question_table_row_becomes_question_and_marks():
    rows = [["1.", "उस समूह का चयन करें<br/>क. अमरबेल<br/>ख. कैक्टस", "1"], ["कालम I", "कालम II"]]
    assert st._table_lines(rows) == ["1. उस समूह का चयन करें", "क. अमरबेल", "ख. कैक्टस", "1", "कालम I | कालम II"]


def test_vi_alternative_whole_question():
    paper = parse("1. Identify the leader in the picture", "Note: The following question is for Visually Impaired Candidates only in lieu of",
                  "Q. No. 1", "Which reason led to the Swaraj party?", "1")
    q = paper.questions()[0]
    assert q.vi_replaces == "question" and q.vi_lines == ["Which reason led to the Swaraj party?"]


def test_vi_alternative_mid_line_part():
    paper = parse("1. आहार नली", "चित्र: मानव आहार नली दृष्टिबाधित विद्यार्थियों के लिए घ. पचा हुआ भोजन?", "4")
    q = paper.questions()[0]
    assert q.vi_replaces == "part" and q.lines[-1] == "चित्र: मानव आहार नली" and q.vi_lines == ["घ. पचा हुआ भोजन?"]


def test_check_reports_gaps_and_wrong_totals():
    paper = parse("1. One 1", "2. Two")
    failures = st.check(paper)
    assert any("missing [3]" in f for f in failures)
    assert any("marks add up to 1" in f for f in failures)
    assert "Q2: no marks found" in failures


def test_section_title_and_marks_notes_are_not_question_text():
    paper = parse("1. Mark the places", "Note: The following question is for Visually Impaired Candidates only in lieu of",
                  "Name the places. (1x2=", "2)", "SECTION B", "GEOGRAPHY (20 marks)", "2. Next 1")
    q1, q2 = paper.questions()
    assert q1.vi_lines == ["Name the places."]
    assert paper.sections[1].title == "GEOGRAPHY (20 marks)" and q2.lines == ["Next"]


def test_options_on_one_line_are_split():
    assert st.split_options("(क) i और ii (ख) iii और iv") == ["(क) i और ii", "(ख) iii और iv"]
    assert st.split_options("(क). वित्त मंत्रालय (ख).रिजर्व बैंक") == ["(क). वित्त मंत्रालय", "(ख).रिजर्व बैंक"]
    assert st.split_options("अभिकथन (A) और कारण (R) दीजिए: क. x ख. y") == ["अभिकथन (A) और कारण (R) दीजिए:", "क. x", "ख. y"]
    assert st.split_options("Assertion (A): Tallness of a pea plant") == ["Assertion (A): Tallness of a pea plant"]
    paper = parse("1. कौन?", "(क) a (ख) b", "(ग) c (घ) d", "1")
    assert len(paper.questions()[0].options) == 4


def test_shared_note_goes_to_the_questions_it_covers():
    paper = st.parse(["Maximum Marks: 80", "SECTION A",
                      "1. Which activity?", "A. a", "B. b", "C. c", "D. d", "1",
                      "The following two questions consist of two statements – Assertion (A) and Reason (R).",
                      "A. Both true", "B. Both true, not explanation", "C. A true", "D. R true",
                      "2. Assertion (A): x", "Reason (R): y", "1", "3. Assertion (A): z", "1", "4. Plain", "1"])
    q1, q2, q3, q4 = paper.questions()
    assert len(q1.options) == 4 and not any("following" in x for x in q1.lines)
    # Marks lost by OCR: assertion-reason options are kept; four lettered sub-parts of a case question are not.
    marks_lost = st.parse(["SECTION A", "1. पहला प्रश्न", "3", "प्रश्न संख्या 2 में दो कथन हैं - अभिकथन (A) और कारण (R)।",
                           "क. a", "ख. b", "ग. c", "घ. d", "2. अभिकथन (A): x", "कारण (R): y",
                           "3. चित्र देखें।", "क. कौन?", "ख. क्यों?", "ग. कैसे?", "घ. कहाँ?"])
    assert [len(q.options) for q in marks_lost.questions()] == [0, 4, 0]
    assert q2.lines[0].startswith("The following") and len(q2.options) == 4
    assert q3.lines[0].startswith("The following") and len(q3.options) == 4
    assert not q4.options


def test_markdown_row_spread_over_lines_is_one_question():
    block = "| 2 | In a genetic experiment, plants were crossed.\n(i) Show the gametes.\n(ii) Show the ratio. | 3 |"
    unclosed = "| 3 | Neha ate eggs.\nA. Which is rich in protein?"
    paper = parse("1. Draw a neuron.", "3", *st._block_lines(block), *st._block_lines(unclosed))
    q2, q3 = paper.questions()[1:]
    assert q2.marks == 3 and q3.lines == ["Neha ate eggs.", "A. Which is rich in protein?"]
    assert q2.lines == ["In a genetic experiment, plants were crossed.", "(i) Show the gametes.", "(ii) Show the ratio."]


def test_parser_resyncs_after_ocr_drops_question_numbers():
    body = [f"{n}. Q{n}" for n in range(1, 8)] + ["Text of eight", "9 garbled nine", "10. Ten", "11. Eleven"]
    paper = parse(*body)
    assert [q.number for q in paper.questions()] == [1, 2, 3, 4, 5, 6, 7, 10, 11]
    assert "Q8–9: number not found; that text is part of Q7" in paper.problems
    assert [q.number for q in parse("1. One", "2. Two", "7. Seven is too far ahead").questions()] == [1, 2]


def test_ocr_repeat_block_is_dropped_but_short_lines_elsewhere_stay(monkeypatch):
    import ocr

    long = "था, जो दुनिया के दूर-दूर के हिस्सों को जोड़ता था। इस कथन को समझाइए"
    blocks = [{"text": f"5. प्रश्न\n{long}\nसमझाइए।\n1"}, {"text": f"{long}\nसमझाइए।\n6. अगला\n1"}]
    monkeypatch.setattr(ocr, "ocr_pdf", lambda path: [{"page": 1, "blocks": blocks}])
    lines, _ = st.ocr_lines(Path("x.pdf"))
    assert lines == ["5. प्रश्न", long, "समझाइए।", "1", "6. अगला", "1"]


def test_language_comes_from_the_text_not_the_file_name():
    assert st.language(["1. Which is right?", "A. x"]) == "en"
    assert st.language(["1. कौन सा सही है? (DNA)", "क. x"]) == "hi"


def test_scanned_or_hindi_pdf_goes_to_ocr(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(st, "ocr_lines", lambda path: (["from OCR"], []))
    monkeypatch.setattr(st, "PdfReader", lambda path: SimpleNamespace(pages=[None] * 3))
    for layer, source in (([], "indic-ocr"), (["Page 1 stamp"] * 3, "indic-ocr"),
                          (["दृणिबाणिर् " * 100], "indic-ocr"), (["An English sentence. " * 100], "text layer")):
        monkeypatch.setattr(st, "text_layer_lines", lambda path, layer=layer: layer)
        assert st.paper_lines(Path("x.pdf"))[0] == source
