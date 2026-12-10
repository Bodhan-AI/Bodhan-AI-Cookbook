"""Stage 2: a paper's text -> sections and questions (number, marks, text, options, VI alternative).

    python structure.py sample_data/SocialScience-SQP_hi.pdf

Source per paper: the PDF text layer when it is clean (English papers), indic-ocr when the
text layer is Devanagari (CBSE's Hindi PDFs extract as garbage, e.g. "दृष्टिबाधित" -> "दृणिबाणिर्").
Both are turned into plain lines first; one rule-based state machine then reads the lines.
Rules, not an LLM, so no question is ever reworded. Anything uncertain goes into `problems`.
"""

import html
import itertools
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from pypdf import PdfReader

# ---------------------------------------------------------------- patterns (English + Hindi)
# Headings start the line, optionally after the "Sr.No" / "प्र. क्र." column header;
# "Q19. In Section B" (instructions) and "Map for Q. no. 9 (Section A)" (last page) are not headings.
SECTION = re.compile(r"^(?:Sr\.?\s*No\.?\s*|प्र\.\s*क्र\.\s*)?(?:(?:SECTION|Section)\s*[–-]?\s*([A-D])\b|खंड[\s.\-–]*['‘’]?\s*([कखगघब]))")
SECTION_TITLE = re.compile(r"^[^\d]{3,40}\(\s*\d+\s*(?:marks|अंक)\s*\)\s*$", re.I)  # line after a heading
MARKS_NOTE = re.compile(r"\(?\s*\d+\s*[x×+]\s*\d+\s*=\s*\d*\s*\)?|^\s*=?\s*\d\s*\)\s*$|=\s*\d\s*\)")  # "(1x2=2)", "(1+1=", "2)"
HEADING_MARK = re.compile(r"QUESTION\s*\((\d)\s*marks?\)", re.I)  # "MAP SKILL-BASED QUESTION (3 marks)" heads the next question
# "5.", "5A.", "6 A.", "13 Draw", "5. (क).", "**17A.**" — the number must be the next one expected (see parse()).
QUESTION = re.compile(r"^\**\s*(\d{1,2})\s*([AB])?\s*(\.)?\**\s*(?:\(([कख])\)\s*\.?)?(?:\s+|$)(.*)$")
MATCH_OPTION = re.compile(r"^[A-Dक-घ]\s*[-–]?\s*\d")  # "2.A-2, B-4" is an option of a match-the-following question
OR_LINE = re.compile(r"^\s*(?:OR|अथवा|या)\s*$")
# "For visually impaired students", "दृष्टि बाधित शिक्षार्थियों के लिए" — OCR sometimes puts it mid-line, between
# the original part and its replacement, so the parser splits the line there.
VI_NOTE = re.compile(r"(?:for\s+)?visually\s+impaired(?:\s+(?:students|candidates|learners))?(?:\s+only)?"
                     r"|दृष्टि\s*बाधित\s*\S*\s*के\s*लिए|दृष्टिहीन\s*\S*\s*के\s*लिए", re.I)
VI_WHOLE = re.compile(r"in lieu of|स्थान पर", re.I)  # "…in lieu of Q. No. 2": replaces the whole question
VI_TARGET = re.compile(r"(?:Q(?:uestion)?\.?\s*(?:No\.?)?|प्रश्न संख्या)\s*(\d{1,2})")
VI_TARGET_LINE = re.compile(r"^(?:Q\.?\s*No\.?|Question)\s*\d{1,2}\s*\.?$", re.I)  # second line of an English note
OPTION = re.compile(r"^\(?([A-D]|[क-घ])(?:\)\.?|\.)\s*\S")  # "A. x", "(क) x", "(क). x", "(ख).x"
# An option marker inside a line: OCR puts "(क) i और ii (ख) iii और iv" on one line.
OPTION_MARK = re.compile(r"(?:(?<=\s)|^)\(?([A-D]|[क-घ])(?:\)\.?|\.)(?=\s*\S)")
OPTION_LETTERS = ("ABCD", "कखगघ")
# "The following two questions consist of…" / "प्रश्न संख्या 8 और 9 में दो कथन हैं…": a note shared by the next
# question(s), with its own options; it sits after the previous question in the paper.
SHARED_NOTE = re.compile(r"^The following (two )?questions? consists?\b|^प्रश्न संख्या\s*(\d+(?:\s*(?:और|तथा)\s*\d+)?)\s*में", re.I)
BARE_MARK = re.compile(r"^\(?([1-5])\)?$")
TRAILING_MARK = re.compile(r"(?<=[^\d\s(+=])\s+([1-5])$")  # "…impulses?  3", "…उदाहरण 2", "…चुनिए- 1"
EXPLICIT_MARK = re.compile(r"\((\d)\)\s*$|\((\d)\s*(?:marks?|अंक)\)|=\s*(\d)\)")
TOTAL_QUESTIONS = re.compile(r"(\d{1,3})\s*(?:questions|प्रश्न)", re.I)
MAX_MARKS = re.compile(r"(?:Maximum Marks|Max\. Marks|अधिकतम अंक)\s*:?\s*(\d{2,3})")
SECTION_MARKS = re.compile(r"Each Section is of (\d+) Marks|प्रत्येक खंड (\d+) अंकों", re.I)
PAGE_NOTE = re.compile(r"Please note that the assessment scheme|^i\.e\. 2025-26|कृपया ध्यान दें, शैक्षणिक सत्र")
MAX_SKIP = 3  # question numbers OCR may lose in a row before the parser resyncs
DEVANAGARI = re.compile(r"[ऀ-ॿ]")
MIN_CHARS_PER_PAGE = 200  # a typed exam page has 1,500+; a scan has none, or a stamp or header


@dataclass
class Question:
    number: int
    lines: list[str] = field(default_factory=list)  # includes internal choices ("OR" lines stay in)
    marks: int | None = None
    options: list[str] = field(default_factory=list)
    vi_lines: list[str] = field(default_factory=list)  # CBSE's replacement for visually impaired candidates
    vi_replaces: str | None = None  # "question" (read vi_lines instead) or "part" (read them after the question)
    mark_hints: list[int] = field(default_factory=list)
    explicit_marks: int | None = None


@dataclass
class Section:
    name: str
    title: str = ""  # "HISTORY (20 marks)", "राजनीतिक विज्ञान (20 अंक)"
    questions: list[Question] = field(default_factory=list)


@dataclass
class Paper:
    source: str
    lang: str = "en"
    instructions: list[str] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    stated_questions: int | None = None
    stated_marks: int | None = None
    stated_section_marks: int | None = None
    problems: list[str] = field(default_factory=list)

    def questions(self) -> list[Question]:
        return [q for s in self.sections for q in s.questions]


# ---------------------------------------------------------------- sources -> plain lines
def _clean(line: str) -> str:
    return re.sub(r"\s+", " ", line.replace("**", "")).strip()


def text_layer_lines(pdf_path: Path) -> list[str]:
    lines = []
    for page in PdfReader(pdf_path).pages:
        page_lines = [_clean(x) for x in (page.extract_text() or "").splitlines()]
        page_lines = [x for x in page_lines if x]
        if len(page_lines) > 1 and page_lines[0].isdigit() and PAGE_NOTE.search(page_lines[1]):
            page_lines = page_lines[1:]  # page number
        lines += [x for x in page_lines if not PAGE_NOTE.search(x)]
    return lines


def _cell_text(cell: str) -> list[str]:
    cell = re.sub(r"<br\s*/?>", "\n", cell)
    return [_clean(html.unescape(x)) for x in re.sub(r"<[^>]+>", "", cell).splitlines() if _clean(x)]


def _table_lines(rows: list[list[str]]) -> list[str]:
    """Question tables (number | text | marks) become question lines + a marks line; other tables become rows."""
    out = []
    for cells in rows:
        cells = [c for c in cells]
        texts = [_cell_text(c) for c in cells]
        flat = [" ".join(t) for t in texts]
        if len(cells) >= 2 and re.fullmatch(r"[1-5]", flat[-1]):
            body = texts[:-1]
            if len(body) >= 2 and re.fullmatch(r"\d{1,2}\.?", flat[0]):
                first = body[1][0] if body[1] else ""
                out.append(f"{flat[0].rstrip('.')}. {first}")
                out += body[1][1:] + [x for t in body[2:] for x in t]
            else:
                out += [x for t in body for x in t]
            out.append(flat[-1])
        elif len(cells) == 2 and re.fullmatch(r"\d{1,2}\.?", flat[0]) and texts[1]:
            out.append(f"{flat[0].rstrip('.')}. {texts[1][0]}")  # number | text, marks cell missing
            out += texts[1][1:]
        elif any(flat):
            out.append(" | ".join(x for x in flat if x) if len(cells) > 1 else flat[0])
    return out


def _join_open_rows(raw: list[str]) -> list[str]:
    """OCR can spread one Markdown row over several lines ("| 14 | In a genetic…", "(i) Show…", "…sapling. | 3 |")."""
    out, open_row = [], None
    for line in (x.strip() for x in raw):
        if open_row is not None:
            open_row.append(line)
            if line.endswith("|"):
                out.append("<br>".join(open_row))
                open_row = None
        elif line.startswith("|") and not line.endswith("|") and line.count("|") >= 2:
            open_row = [line]
        else:
            out.append(line)
    if open_row:  # never closed: the first line is the row, the rest stays as text
        out += [open_row[0] + " |", *open_row[1:]]
    return out


def _block_lines(text: str) -> list[str]:
    out = []
    # HTML tables -> rows of cells
    for part in re.split(r"(<table>.*?</table>)", text, flags=re.S):
        if part.startswith("<table>"):
            rows = [re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S) for r in re.findall(r"<tr>(.*?)</tr>", part, re.S)]
            out += _table_lines(rows)
            continue
        md_rows = []
        for line in _join_open_rows(part.splitlines()):
            if line.startswith("|") and line.endswith("|"):
                if not re.fullmatch(r"[|:\-\s]+", line):
                    md_rows.append(line.strip("|").split("|"))
                continue
            if md_rows:
                out += _table_lines(md_rows)
                md_rows = []
            # A lone LaTeX box holds the marks: "$$ \mathbf{1} $$" = 1, "$$ \frac{2}{5} $$" = 2 (5 is the page).
            latex = re.fullmatch(r"\$\$(.*)\$\$", line)
            if latex:
                if latex.group(1).strip() in ("OR", "अथवा"):
                    out.append(latex.group(1).strip())
                    continue
                n = re.search(r"\d+", latex.group(1))
                if n and 1 <= int(n.group()) <= 5:
                    out.append(n.group())
                continue
            line = _clean(re.sub(r"<[^>]+>", "", line))
            if line and not PAGE_NOTE.search(line):
                out.append(line)
        if md_rows:
            out += _table_lines(md_rows)
    return out


def ocr_lines(pdf_path: Path) -> tuple[list[str], list[str]]:
    import ocr  # only Hindi papers need the API

    lines, problems = [], []
    for page in ocr.ocr_pdf(pdf_path):
        if "error" in page:
            problems.append(f"page {page['page']} could not be read by OCR")
            lines.append(f"[page {page['page']} could not be read]")
        seen, in_repeat = set(), False
        for block in page["blocks"]:
            # OCR sometimes returns the same text in two blocks of a page (Hindi SST p2: Q5 twice). A repeated
            # long line starts a repeat; short lines ("समझाइए।") are dropped only inside one, since "1" or
            # "अथवा" legitimately recur.
            for x in _block_lines(block["text"]):
                key = re.sub(r"[\"“”‘’']", "", x)
                if key in seen and (len(x) > 20 or in_repeat):
                    in_repeat = True
                    continue
                in_repeat = False
                seen.add(key)
                lines.append(x)
    return lines, problems


def paper_lines(pdf_path: Path) -> tuple[str, list[str], list[str]]:
    layer = text_layer_lines(pdf_path)
    text = "".join(layer).replace(" ", "")
    # Hindi PDFs extract as garbage and a scanned paper has (almost) no text layer: both need OCR.
    scanned = len(text) < MIN_CHARS_PER_PAGE * len(PdfReader(pdf_path).pages)
    if scanned or len(DEVANAGARI.findall(text)) > 0.3 * len(text):
        return ("indic-ocr", *ocr_lines(pdf_path))
    return "text layer", layer, []


def language(lines: list[str]) -> str:
    """"hi" when Devanagari letters outnumber Latin ones (Hindi papers keep some English terms), else "en"."""
    text = "".join(lines)
    return "hi" if len(DEVANAGARI.findall(text)) > len(re.findall(r"[A-Za-z]", text)) else "en"


# ---------------------------------------------------------------- lines -> paper
def parse(lines: list[str], source: str = "") -> Paper:
    paper = Paper(source=source)
    q: Question | None = None
    in_vi = False
    heading_marks = None
    after_heading = False
    first_line = False
    previous = ""
    shared: list[str] = []  # a note for the next question(s)
    shared_left = 0  # how many questions still need it
    collecting = False
    for line in lines:
        hyphenated, previous = previous.endswith(("-", "–")), line  # "कोविड-" / "19 महामारी" is not question 19
        if not paper.sections:
            m = SECTION.search(line)
            if not m:
                paper.instructions.append(line)
                continue
        m = SECTION.search(line)
        if m and len(line) < 60:  # a heading, not a question that mentions "Section A"
            name = m.group(1) or m.group(2)
            if not paper.sections or paper.sections[-1].name != name:
                paper.sections.append(Section(name))
            after_heading = True
            continue
        if after_heading and SECTION_TITLE.match(line):
            paper.sections[-1].title = line
            continue
        after_heading = False

        expected = (q.number + 1) if q else 1
        qm = QUESTION.match(line)
        # "18." or "33" alone starts a question; "2" alone is a marks figure (marks never exceed 5 in these papers).
        if qm and not (qm.group(5) or qm.group(3) or qm.group(2) or int(qm.group(1)) > 5):
            qm = None
        if qm and not hyphenated and not MATCH_OPTION.match(qm.group(5)):
            n, variant = int(qm.group(1)), qm.group(2) or qm.group(4)
            # OCR can drop or garble a number ("28" gone, "29" read as "9"). An unmistakable "30." up to
            # MAX_SKIP ahead resyncs, so one bad number doesn't merge the rest of the paper into one question.
            if q and qm.group(3) and n > 5 and expected < n <= expected + MAX_SKIP and variant not in ("B", "ख"):
                paper.problems.append(f"Q{expected}–{n - 1}: number not found; that text is part of Q{q.number}"
                                      if n - 1 > expected else f"Q{expected}: number not found; that text is part of Q{q.number}")
                expected = n
            if n == expected and variant not in ("B", "ख"):
                q = Question(n, explicit_marks=heading_marks)
                heading_marks = None
                collecting = False
                if shared_left:
                    q.lines += shared
                    q.options += [x for x in shared if OPTION.match(x)]
                    shared_left -= 1
                paper.sections[-1].questions.append(q)
                in_vi = False
                line = qm.group(5)
                explicit = EXPLICIT_MARK.search(line)
                if explicit:
                    q.explicit_marks = int(next(g for g in explicit.groups() if g))
                line, first_line = _take_trailing_mark(q, line), not line  # "18." alone: marks end the next line
                if line:
                    q.lines.append(line)
                continue
            if q and n == q.number and variant in ("B", "ख"):
                q.lines.append(qm.group(5))  # second internal choice, e.g. "5B."
                continue
        if q is None:
            paper.instructions.append(line)  # e.g. "Sr.No SECTION A" header remnants
            continue

        heading = HEADING_MARK.search(line)
        if heading:
            heading_marks = int(heading.group(1))
            continue
        bare = BARE_MARK.match(line)
        if bare:
            q.mark_hints.append(int(bare.group(1)))
            continue
        line = MARKS_NOTE.sub("", line).strip()  # the marks are announced separately
        if not line:
            continue
        note = VI_NOTE.search(line)
        if note:
            in_vi = True
            q.vi_replaces = q.vi_replaces or ("question" if VI_WHOLE.search(line) else "part")
            target = VI_TARGET.search(line)
            if target and int(target.group(1)) != q.number:
                paper.problems.append(f"Q{q.number}: VI note refers to question {target.group(1)}")
            if q.vi_replaces == "question":
                continue  # the whole line is the note
            before, after = line[: note.start()].strip(" *:-–("), line[note.end():].strip(" *:-–)")
            if before:
                q.lines.append(before)
            if after:
                q.vi_lines.append(after)
            continue
        if in_vi and not q.vi_lines and VI_TARGET_LINE.match(line):
            continue  # "Q. No. 2" finishing "…in lieu of"
        if in_vi:
            q.vi_lines.append(line)
            continue
        if first_line:
            line, first_line = _take_trailing_mark(q, line), False
        shared_note = SHARED_NOTE.match(line)
        if shared_note:
            shared, collecting = [], True
            shared_left = 2 if shared_note.group(1) or re.search(r"और|तथा", shared_note.group(2) or "") else 1
        for piece in split_options(line):
            if collecting:
                shared.append(piece)
                continue
            if OPTION.match(piece):
                q.options.append(piece)
            q.lines.append(piece)

    _finish(paper)
    return paper


def split_options(line: str) -> list[str]:
    """Split a line holding a run of consecutive option markers ("(क) x (ख) y", "…दीजिए: क. x ख. y") into one line each."""
    marks = list(OPTION_MARK.finditer(line))
    for i, m in enumerate(marks):
        letters = next((x for x in OPTION_LETTERS if m.group(1) in x), "")
        run = [m]
        for nxt in marks[i + 1:]:
            if letters.find(nxt.group(1)) == letters.find(run[-1].group(1)) + 1:
                run.append(nxt)
        if len(run) >= 2:
            cuts = [r.start() for r in run] + [len(line)]
            head = line[: cuts[0]].strip()
            return ([head] if head else []) + [line[a:b].strip() for a, b in itertools.pairwise(cuts)]
    return [line]


def _take_trailing_mark(q: Question, line: str) -> str:
    trailing = TRAILING_MARK.search(line)
    if not trailing:
        return line
    q.mark_hints.append(int(trailing.group(1)))
    return line[: trailing.start()]


def _finish(paper: Paper) -> None:
    paper.sections = [s for s in paper.sections if s.questions]  # "Section B is Chemistry…" in the instructions
    head = " ".join(paper.instructions)
    for pattern, attr in ((TOTAL_QUESTIONS, "stated_questions"), (MAX_MARKS, "stated_marks"), (SECTION_MARKS, "stated_section_marks")):
        m = pattern.search(head)
        if m:
            setattr(paper, attr, int(next(g for g in m.groups() if g)))
    for q in paper.questions():
        hints = q.mark_hints
        if q.explicit_marks:
            q.marks = q.explicit_marks
        elif len(set(hints)) == 1:
            q.marks = hints[0]  # one value, possibly repeated for each internal choice
        elif hints and not any(OR_LINE.match(x) for x in q.lines):
            q.marks = sum(hints)  # sub-parts marked separately, e.g. a case-based 1 + 1 + 2
        else:
            paper.problems.append(f"Q{q.number}: marks unclear (hints {hints})")
        # "A./B." lines in longer questions are sub-parts, not MCQ options. Marks lost by OCR: options that came
        # with an assertion-reason note are still an MCQ (Hindi Science Q32); four lettered sub-parts of a
        # case-based question (Hindi Science Q38) are not.
        shared_mcq = q.marks is None and len(q.options) == 4 and any(SHARED_NOTE.match(x) for x in q.lines)
        if q.marks != 1 and not shared_mcq:
            q.options = []


# ---------------------------------------------------------------- self-consistency checks
def check(paper: Paper) -> list[str]:
    """Checks against the paper's own General Instructions. Each string is one failure."""
    failures = []
    numbers = [q.number for q in paper.questions()]
    if paper.stated_questions and numbers != list(range(1, paper.stated_questions + 1)):
        missing = sorted(set(range(1, paper.stated_questions + 1)) - set(numbers))
        failures.append(f"found {len(numbers)} of {paper.stated_questions} questions; missing {missing}")
    total = sum(q.marks or 0 for q in paper.questions())
    if paper.stated_marks and total != paper.stated_marks:
        failures.append(f"marks add up to {total}, paper states {paper.stated_marks}")
    if paper.stated_section_marks:
        for s in paper.sections:
            got = sum(q.marks or 0 for q in s.questions)
            if got != paper.stated_section_marks:
                failures.append(f"section {s.name}: marks add up to {got}, instructions state {paper.stated_section_marks}")
    failures += [f"Q{q.number}: no marks found" for q in paper.questions() if q.marks is None]
    return failures


def to_json(paper: Paper) -> dict:
    data = asdict(paper)
    for s in data["sections"]:
        for q in s["questions"]:
            del q["mark_hints"], q["explicit_marks"]
    return data


def build(pdf: Path) -> tuple[Paper, list[str], Path]:
    """Parse one PDF; writes outputs/<pdf stem>/paper.json. Returns the paper, its check failures and the folder."""
    source, lines, problems = paper_lines(pdf)
    paper = parse(lines, source)
    paper.lang = language(lines)
    paper.problems = problems + paper.problems
    failures = check(paper)
    out = Path(__file__).parent / "outputs" / pdf.stem
    out.mkdir(parents=True, exist_ok=True)
    (out / "paper.json").write_text(json.dumps(to_json(paper), ensure_ascii=False, indent=1), encoding="utf-8")
    return paper, failures, out


if __name__ == "__main__":
    pdf = Path(sys.argv[1])
    paper, failures, out = build(pdf)
    qs = paper.questions()
    print(f"{pdf.name}: source={paper.source}; {len(paper.sections)} sections, {len(qs)} questions, "
          f"{sum(q.marks or 0 for q in qs)} marks; {sum(bool(q.vi_lines) for q in qs)} with a VI alternative")
    for line in paper.problems + failures:
        print("  !!", line)
    print(f"-> {out / 'paper.json'}")
