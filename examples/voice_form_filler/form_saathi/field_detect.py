"""Blank form image -> FormSchema. OCR says WHAT the labels are; regions.py says WHERE everything is.

1. Erase rules and boxes, OCR the clean page (with a fallback ladder: indic-ocr can 502 on dense forms).
2. Align OCR lines to OpenCV text rows with a small dynamic programme over estimated character counts.
3. Split each row's words across its segments, so "Name: …  Relationship: …" becomes two labels.
4. Attach an answer region to every label: tick boxes, comb cells, table cell, underline(s) or blank space.
"""
from __future__ import annotations

import io
import re

import cv2
import numpy as np
from PIL import Image

from . import config
from .bodhan_client import BodhanClient, BodhanError, OcrFailed
from .models import Box, Field, FormSchema, Option
from .regions import Structure, clean_page, find_structure

BOX_TOKEN = re.compile(r"\[\s?[xX✓]?\s?\]")
LATEX = [(r"\\text\{([^}]*)\}", r"\1"), (r"\\[a-zA-Z]+", " "), (r"[\$\{\}]", " ")]


# ---------------------------------------------------------------------------------------------- OCR
def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def ocr_page(client: BodhanClient, page: Image.Image, clean: Image.Image,
             rows: list[list[Box]] | None = None) -> tuple[dict, float, str, list[str]]:
    """Try the cleaned page first (it only needs to read text), then fall back. Returns (ocr, scale, name, notes)."""
    attempts = [("clean", clean, 1.0), ("original", page, 1.0), ("clean@1200", clean, 1200 / max(clean.size)),
                ("clean@877", clean, 877 / max(clean.size))]
    notes = []
    prepared = []
    for name, im, scale in attempts:
        if scale < 1.0:
            im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
        prepared.append((name, _png(im), min(scale, 1.0)))
    for name, png, scale in prepared:  # a cached success anywhere on the ladder costs nothing
        hit = client.ocr_cached(png) if hasattr(client, "ocr_cached") else None
        if hit is not None:
            return hit, scale, name, notes
    for name, png, scale in prepared:
        try:
            return client.ocr(png), scale, name, notes
        except OcrFailed as e:
            notes.append(f"OCR attempt '{name}' failed: {e}")
    if rows:
        merged = ocr_in_strips(client, clean, rows, notes)
        if merged:
            return merged, 1.0, merged["attempt"], notes
    raise OcrFailed(502, "ocr_failed", "indic-ocr could not read this page at any resolution. " + " | ".join(notes))


def strip_cuts(rows: list[list[Box]], height: int, n: int) -> list[int]:
    """y positions that split the page into n bands, each cut in the blank gap between two text rows."""
    gaps = [(rows[i][0].y2 + rows[i + 1][0].y1) // 2 for i in range(len(rows) - 1)
            if rows[i + 1][0].y1 - max(s.y2 for s in rows[i]) > 4]
    cuts = []
    for k in range(1, n):
        target = height * k / n
        if gaps:
            cuts.append(min(gaps, key=lambda g: abs(g - target)))
    return [0] + sorted(set(cuts)) + [height]


def ocr_in_strips(client: BodhanClient, clean: Image.Image, rows: list[list[Box]], notes: list[str]) -> dict | None:
    """Last resort for dense pages: OCR horizontal bands separately and stitch the blocks back together.

    A band that still fails is dropped, so the result may be partial (the helper adds missing fields)."""
    for n in (3, 5):
        cuts = strip_cuts(rows, clean.height, n)
        blocks, ok = [], 0
        for y0, y1 in zip(cuts, cuts[1:], strict=False):
            band = clean.crop((0, y0, clean.width, y1))
            try:
                res = client.ocr(_png(band))
            except OcrFailed as e:
                notes.append(f"OCR strip {y0}-{y1} failed: {str(e)[:120]}")
                continue
            ok += 1
            for b in res.get("blocks", []):
                x1, by1, x2, by2 = b["bbox_xyxy"]
                blocks.append({**b, "order": len(blocks), "bbox_xyxy": [x1, by1 + y0, x2, by2 + y0]})
        if ok == len(cuts) - 1 or (n == 5 and ok):
            return {"markdown": "", "blocks": blocks, "attempt": f"clean@strips {ok}/{len(cuts) - 1}"}
    return None


def clean_ocr_text(t: str) -> str:
    """indic-ocr turns stray marks into LaTeX, e.g. '$\\lfloor \\text{Male}$'. Keep the words only."""
    t = re.sub(r"(?i)</t[dh]>|</tr>|<br\s*/?>|</p>|</li>", "\n", t)  # table cells -> one line each
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"(?m)^\s*\|?\s*[-:| ]+\|?\s*$", "", t)  # markdown table rules
    t = t.replace("|", "\n")
    for pat, rep in LATEX:
        t = re.sub(pat, rep, t)
    t = BOX_TOKEN.sub(" ", t)
    t = re.sub(r"[☐□■☑☒✓✔❑❒◻◽▢]", " ", t)  # tick-box glyphs printed as characters
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in t.split("\n"))


def ocr_lines(ocr: dict, scale: float = 1.0) -> tuple[list[str], list[float | None]]:
    """OCR text as lines in reading order, plus an estimated y (page pixels) for each line.

    Blocks only have one bbox, so a block's lines are spread evenly over its height. Repeated lines
    from overlapping blocks (indic-ocr sometimes returns a title in both 'Header' and 'Section-title')
    are dropped.
    """
    lines: list[str] = []
    ys: list[float | None] = []
    for b in sorted(ocr.get("blocks", []), key=lambda b: b.get("order", 0)):
        block_lines = [t for t in clean_ocr_text(b.get("text") or "").split("\n") if t.strip()]
        if not block_lines:
            continue
        y1, y2 = b["bbox_xyxy"][1] / scale, b["bbox_xyxy"][3] / scale
        step = (y2 - y1) / len(block_lines)
        for i, t in enumerate(block_lines):
            y = y1 + (i + 0.5) * step
            if any(t == prev and (py is None or abs(py - y) < 120) for prev, py in zip(lines[-4:], ys[-4:], strict=False)):
                continue
            lines.append(t)
            ys.append(y)
    if not lines:  # some responses only fill the markdown
        lines = [t for t in clean_ocr_text(ocr.get("markdown", "")).split("\n") if t.strip()]
        ys = [None] * len(lines)
    return lines, ys


def detect_language(lines: list[str]) -> str:
    counts: dict[str, int] = {}
    for ch in "".join(lines):
        cp = ord(ch)
        for code, lo, hi in config.SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[code] = counts.get(code, 0) + 1
    letters = sum(1 for ch in "".join(lines) if ch.isalpha())
    if counts and max(counts.values()) > 0.3 * max(1, letters):
        return max(counts, key=counts.get)
    return "en"


# ---------------------------------------------------------------------------------------- alignment
def nchars(text: str) -> int:
    return max(1, len(re.sub(r"\s+", " ", text).strip()))


def align(lines: list[str], rows: list[list[Box]], ys: list[float | None] | None = None
          ) -> list[tuple[int, list[int], int]]:
    """Map OCR lines onto CV text rows. Returns [(row, [line indices], rows spanned)].

    A row may hold up to 4 OCR lines (labels side by side); a line may wrap over 2 rows; either side
    may skip items (OCR misses faint text, CV picks up noise). Cost = relative error between the row's
    ink width converted to characters and the OCR character count.
    """
    if not lines or not rows:
        return []
    px_per_char = sum(s.w for r in rows for s in r) / max(1, sum(nchars(t) for t in lines))
    skip_row, skip_line = 0.9, 0.9
    pairs: list[tuple[int, list[int], int]] = []
    for _ in range(2):  # the second pass re-estimates px_per_char from the matched pairs
        R, N = len(rows), len(lines)
        inf = float("inf")
        dp = [[inf] * (N + 1) for _ in range(R + 1)]
        back: list[list[tuple | None]] = [[None] * (N + 1) for _ in range(R + 1)]
        dp[0][0] = 0.0

        row_h = float(np.median([r[0].h for r in rows]))

        def pos(r: int, i: int, row_h: float = row_h) -> float:
            """Penalty when the OCR block puts this line far from the CV row (blocks are coarse: be lenient)."""
            if not ys or ys[i] is None:
                return 0.0
            return 0.4 * min(1.0, max(0.0, abs(ys[i] - rows[r][0].cy) - 2 * row_h) / (6 * row_h))

        def err(width: float, chars: int, ppc: float = px_per_char) -> float:
            est = width / ppc
            return abs(est - chars) / max(est, chars)

        for r in range(R + 1):
            for i in range(N + 1):
                cur = dp[r][i]
                if cur == inf:
                    continue
                if r < R and cur + skip_row < dp[r + 1][i]:
                    dp[r + 1][i], back[r + 1][i] = cur + skip_row, ("skip_row",)
                if i < N and cur + skip_line < dp[r][i + 1]:
                    dp[r][i + 1], back[r][i + 1] = cur + skip_line, ("skip_line",)
                if r < R:
                    width = sum(s.w for s in rows[r])
                    for k in range(1, min(4, N - i, len(rows[r])) + 1):
                        c = (cur + err(width, sum(nchars(lines[j]) for j in range(i, i + k))) + 0.05 * (k - 1)
                             + pos(r, i))
                        if c < dp[r + 1][i + k]:
                            dp[r + 1][i + k], back[r + 1][i + k] = c, ("match", k, 1)
                if r + 1 < R and i < N:
                    width = sum(s.w for s in rows[r]) + sum(s.w for s in rows[r + 1])
                    c = cur + err(width, nchars(lines[i])) + 0.3
                    if c < dp[r + 2][i + 1]:
                        dp[r + 2][i + 1], back[r + 2][i + 1] = c, ("match", 1, 2)
        pairs, r, i = [], R, N
        while r or i:
            step = back[r][i]
            if step[0] == "skip_row":
                r -= 1
            elif step[0] == "skip_line":
                i -= 1
            else:
                k, nr = step[1], step[2]
                r, i = r - nr, i - k
                pairs.append((r, list(range(i, i + k)), nr))
        pairs.reverse()
        mw = sum(sum(s.w for s in rows[r]) for r, _, nr in pairs if nr == 1)
        mc = sum(nchars(lines[j]) for _, ls, nr in pairs if nr == 1 for j in ls)
        if mc:
            px_per_char = mw / mc
    return pairs


def split_words(words: list[str], segs: list[Box]) -> list[str]:
    """Group words into len(segs) contiguous phrases whose lengths best match the segment widths.

    Cuts right after a word ending in ':' are preferred: that is where one label ends and the next begins.
    """
    k, n = len(segs), len(words)
    if k == 0:
        return []
    if k == 1 or n < k:
        return [" ".join(words)] + [""] * (k - 1)
    tw = sum(s.w for s in segs)
    tc = len(" ".join(words))
    inf = float("inf")
    # dp[j][i]: best cost putting words[:i] into segs[:j]
    dp = [[inf] * (n + 1) for _ in range(k + 1)]
    back = [[0] * (n + 1) for _ in range(k + 1)]
    dp[0][0] = 0.0
    for j in range(1, k + 1):
        for i in range(j, n - (k - j) + 1):
            for a in range(j - 1, i):
                if dp[j - 1][a] == inf:
                    continue
                group = words[a:i]
                c = dp[j - 1][a] + abs(len(" ".join(group)) / tc - segs[j - 1].w / tw)
                if j < k and group[-1].endswith(":"):
                    c -= 0.04
                if c < dp[j][i]:
                    dp[j][i], back[j][i] = c, a
    out, i = [], n
    for j in range(k, 0, -1):
        a = back[j][i]
        out.append(" ".join(words[a:i]))
        i = a
    return out[::-1]


# ------------------------------------------------------------------------------------------- fields
KIND_RULES = [  # whole words only: "update" is not a date, "statement" is not a state
    (r"signature|thumb|sign here", "signature"), (r"\bphoto(graph)?\b", "photo"),
    (r"aadhaar|aadhar|\bpan\b|account (no|number)|ifsc|passport|voter id|\bepic\b", "sensitive"),
    (r"\be-?mail\b", "email"), (r"\bdate\b|d\.o\.b|\bdob\b|\bbirth\b", "date"),
    (r"\bmobile\b|\bphone\b|contact no|telephone", "phone"),
    (r"\bpin\b|pincode|pin code|postal code|\bzip\b", "pincode"), (r"\bgender\b|\bsex\b", "choice"),
    (r"\baddress\b|\bstreet\b|\blocality\b", "address"),
    (r"\bvillage\b|\btown\b|\bcity\b|\bdistrict\b|\bstate\b|\btehsil\b|\btaluk\b|place of", "proper_noun"),
    (r"\bage\b|\bincome\b|\bclass\b|\bstandard\b|\bgrade\b|\bmarks\b|\byear\b|\bamount\b|number of", "number"),
    (r"\bname\b", "proper_noun"),
    (r"occupation|profession|relationship|\brelation\b|religion|category|caste|purpose|qualification|complaint|"
     r"symptom|reason|remarks|details|description", "description"),
]


def kind_of(label_en: str, has_options: bool) -> str:
    if has_options:
        return "choice"
    low = label_en.lower()
    for pat, kind in KIND_RULES:
        if re.search(pat, low):
            return kind
    return "text"


def slug(label: str) -> str:
    label = re.sub(r"^\s*\d+[.)]\s*", "", label)
    label = re.sub(r"\(.*?\)", "", label)
    label = re.sub(r"^(the|a|an)\s+", "", label.strip(), flags=re.I)
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def _answer_right_of(b: Box, st: Structure, h: int) -> bool:
    """Is there an answer structure (cell, underline, comb) starting just right of this text segment?"""
    near = lambda q: q.yoverlap(b) > 0.3 and b.x2 - 8 <= q.x1 <= b.x2 + 6 * h  # noqa: E731
    if sum(1 for q in st.squares if near(q)) >= 2:
        return True
    # table rows: an empty cell further right on the same row ("Patient name | ______")
    if any(q.yoverlap(b) > 0.5 and b.x2 - 8 <= q.x1 <= b.x2 + 25 * h for q in st.cells):
        return True
    return any(b.x2 - 8 <= u.x1 <= b.x2 + 6 * h and b.y1 <= u.y1 <= b.y2 + h for u in st.underlines)


def _is_box_caption(b: Box, st: Structure, h: int) -> bool:
    """Text right under or over a big empty box: 'Signature of applicant', 'Affix photo here'."""
    return any(min(abs(q.y2 - b.y1), abs(b.y2 - q.y1)) < 2 * h and q.x1 - h < b.cx < q.x2 + h for q in st.big)


def _is_instruction(text: str) -> bool:
    """Declarations and instructions often end in ':' too ("I hereby confirm that:"). They are not fields."""
    core = re.sub(r"\(.*?\)", " ", text.split(":")[0])
    core = re.sub(r"^\s*(\(?[0-9ivx]{1,4}[.)]|[a-z][.)])\s*", "", core.strip(), flags=re.I)
    return len(core.split()) > 10 or bool(re.match(r"(i|we|i/we)\b", core, re.I))


def _boxes_below(b: Box, st: Structure, h: int) -> bool:
    """Comb boxes or an empty cell starting right under this text: it is probably their caption."""
    under = lambda q: b.y2 - 3 <= q.y1 <= b.y2 + 2 * h and b.x1 - h <= q.x1 <= b.x1 + max(b.w, 3 * h)  # noqa: E731
    return sum(1 for q in st.squares if under(q)) >= 2 or any(under(q) for q in st.cells)


def _answer_below(lb: Box, h: int, st: Structure, used: set[int], others: list[Box]):
    """An unclaimed answer area right under a label: a run of comb boxes, an empty cell, or a rule.

    A comb run continues into the next group of boxes only if no other label sits above that group,
    so 'Day', 'Month', 'Year' each keep their own boxes while 'Date of Birth' over DD MM YYYY takes all.
    """
    y_lo, y_hi = lb.y2 - 3, lb.y2 + int(2.5 * h)
    x_start_max = max(lb.x2, lb.x1 + 6 * h)

    def owned_by_other(q: Box) -> bool:
        return any(o.x1 - 4 <= q.cx <= o.x2 + 4 and 0 <= q.y1 - o.y2 <= 2.5 * h for o in others)

    sq = [q for q in st.squares if y_lo <= q.y1 <= y_hi and id(q) not in used and q.x1 >= lb.x1 - 2 * h]
    if sq:
        top = min(q.y1 for q in sq)
        row = sorted((q for q in sq if abs(q.y1 - top) < 6), key=lambda q: q.x1)
        if row and row[0].x1 <= x_start_max and not owned_by_other(row[0]):
            run = [row[0]]
            for q in row[1:]:
                gap = q.x1 - run[-1].x2
                if gap <= 6 or (gap <= 2.5 * run[-1].w and not owned_by_other(q)):
                    run.append(q)
                else:
                    break
            if len(run) >= 2:
                return "comb", run
    cells = [q for q in st.cells if y_lo <= q.y1 <= y_hi and id(q) not in used and q.x1 <= x_start_max and q.x2 >= lb.x1]
    if cells:
        return "cell", [min(cells, key=lambda q: (q.y1, abs(q.x1 - lb.x1)))]
    uls = [u for u in st.underlines if lb.y2 + h // 2 <= u.y1 <= y_hi and id(u) not in used
           and u.x1 <= x_start_max and u.x2 >= lb.x1 + 10]
    if uls:
        return "line", [min(uls, key=lambda u: u.y1)]
    return None


def build_fields(lines: list[str], st: Structure, pairs) -> tuple[list[Field], int]:
    rows = st.rows
    # 1. give every text segment its words
    items = []
    for r, idxs, nr in pairs:
        segs = [(s, r) for s in rows[r]] + ([(s, r + 1) for s in rows[r + 1]] if nr == 2 else [])
        words = " ".join(lines[j] for j in idxs).split()
        for t, (s, rr) in zip(split_words(words, [s for s, _ in segs]), segs, strict=False):
            if t:
                items.append({"text": t, "box": s, "row": rr})
    if not items:
        return [], 24
    h_page = int(np.median([it["box"].h for it in items]))

    # 2. group segments into labels (+ tick-box options); titles and instructions are ignored
    labels: list[dict] = []
    for it in items:
        t, b = it["text"], it["box"]
        cur = labels[-1] if labels and labels[-1]["row"] == it["row"] else None
        sq_left = [q for q in st.squares if q.yoverlap(b) > 0.4 and 0 <= b.x1 - q.x2 <= 1.5 * b.h]
        if cur and sq_left and not t.endswith(":"):
            box = max(sq_left, key=lambda q: q.x2)
            cur["options"].append(Option(text=t, box=box.as_list(), text_bbox=b.as_list()))
        elif (":" in t or re.search(r"signature|thumb|photo", t, re.I) or _answer_right_of(b, st, h_page)
              or _is_box_caption(b, st, h_page) or (len(t.split()) <= 5 and _boxes_below(b, st, h_page))):
            labels.append({"text": t, "box": b, "row": it["row"], "options": []})
        elif cur and not cur["options"] and b.x1 - cur["box"].x2 < 3 * b.h and not _answer_right_of(cur["box"], st, h_page):
            cur["text"] += " " + t
            cur["box"] = cur["box"].union(b)

    content_right = max([u.x2 for u in st.underlines] + [c.x2 for c in st.cells] + [s.x2 for r in rows for s in r])
    used: set[int] = set()  # ids of rules / boxes / cells already given to a label
    fields: list[Field] = []
    fallback: list[tuple[Field, dict]] = []  # labels that found nothing to their right
    for n, lab in enumerate(labels):
        lb, h = lab["box"], h_page
        text = lab["text"]
        label = text.split(":")[0].strip() if ":" in text else text.strip()
        same_row_next = [o for o in labels[n + 1:] if o["row"] == lab["row"]]
        right = same_row_next[0]["box"].x1 - 10 if same_row_next else content_right
        next_label_y = min([o["box"].y1 for o in labels[n + 1:] if o["row"] != lab["row"]] + [10 ** 9])

        f = Field(id="", label=label, kind="text", label_bbox=lb.as_list(), region_type="blank",
                  options=lab["options"], uppercase=bool(re.search(r"capital|block letter", text, re.I)))
        if lab["options"]:
            f.region_type = "checkbox"
        else:
            cells = sorted([q for q in st.cells if q.yoverlap(lb) > 0.3 and lb.x2 - 8 <= q.x1 < right], key=lambda q: q.x1)
            comb = sorted([q for q in st.squares if q.yoverlap(lb) > 0.3 and lb.x2 - 5 <= q.x1 < right], key=lambda q: q.x1)
            uls = [u for u in st.underlines if lb.y1 <= u.y1 <= lb.y2 + h and u.x2 > lb.x2 + 10 and u.x1 < right
                   and id(u) not in used]
            if len(comb) >= 2:
                f.regions, f.region_type = [q.as_list() for q in comb], "comb"
                used.update(id(q) for q in comb)
            elif cells:
                c = cells[0]
                f.regions, f.region_type = [[c.x1 + 6, c.y1 + 4, c.x2 - 6, c.y2 - 4]], "cell"
                used.add(id(c))
            elif uls:
                for u in uls:
                    used.add(id(u))
                    f.regions.append([max(u.x1, lb.x2 + 8), u.y1 - int(1.5 * h), min(u.x2, right), u.y1 - 2])
                for u in st.underlines:  # continuation rules below (a 2-line address)
                    if id(u) in used or not (lb.y2 + h < u.y1 < next_label_y) or u.x1 > lb.x2 + 4 * h:
                        continue
                    if any(it["box"].yoverlap(Box(u.x1, u.y1 - h, u.x2, u.y1)) > 0.5 and it["box"].x1 < u.x1 + 10
                           for it in items):
                        continue
                    used.add(id(u))
                    f.regions.append([u.x1, u.y1 - int(1.5 * h), u.x2, u.y1 - 2])
                f.region_type = "line"
            else:
                below = [q for q in st.big if abs(q.y2 - lb.y1) < 3 * h or abs(q.y1 - lb.y2) < 3 * h]
                if below and (re.search(r"signature|thumb|photo|sign", text, re.I) or _is_box_caption(lb, st, h)):
                    best = min(below, key=lambda q: abs(q.cx - lb.cx))
                    f.regions, f.region_type = [best.as_list()], "box"
                elif _is_instruction(text):
                    continue  # a sentence with nothing to fill next to it: instructions, not a field
                else:
                    f.regions = [[lb.x2 + 12, lb.y1 - 4, right, lb.y2 + 4]]
                    fallback.append((f, lab))
        fields.append(f)

    # Second pass: labels printed ABOVE their answer ("Date of Birth" over DD MM YYYY boxes, "Pincode" over cells).
    label_boxes = [lab["box"] for lab in labels]
    for f, lab in sorted(fallback, key=lambda fl: (fl[1]["box"].y1, fl[1]["box"].x1)):
        found = _answer_below(lab["box"], h_page, st, used, [b for b in label_boxes if b is not lab["box"]])
        if found:
            kind, parts = found
            used.update(id(q) for q in parts)
            if kind == "comb":
                f.regions = [q.as_list() for q in parts]
            elif kind == "cell":
                c = parts[0]
                f.regions = [[c.x1 + 6, c.y1 + 4, c.x2 - 6, c.y2 - 4]]
            else:
                u = parts[0]
                f.regions = [[u.x1, u.y1 - int(1.5 * h_page), u.x2, u.y1 - 2]]
            f.region_type = kind

    for f in fields:
        # Tight layouts (two labels close together on one row) can leave no room: drop degenerate areas.
        f.regions = [r for r in f.regions if r[2] - r[0] >= max(20, h_page) and r[3] - r[1] >= h_page // 2]
        if not f.regions and f.region_type not in ("checkbox",):
            f.region_type, f.include = "none", False  # label found, answer area not: left for handwriting
    return fields, h_page


def finalise(fields: list[Field], client: BodhanClient | None, form_language: str) -> None:
    """English glosses (for kind detection and questions), kinds, unique ids."""
    seen: dict[str, int] = {}
    for n, f in enumerate(fields):
        if form_language == "en" or client is None:
            f.label_en = f.label
        else:
            try:
                f.label_en = client.translate(re.sub(r"^\s*\d+[.)]\s*", "", f.label), "en")
            except BodhanError:  # e.g. rate limit or budget: keep the printed label
                f.label_en = f.label
        f.kind = kind_of(f.label_en, bool(f.options))
        if f.kind == "choice" and not f.options:
            f.kind = "text"
        if f.region_type == "box" and f.kind not in ("signature", "photo"):
            f.kind = "signature"
        base = slug(f.label_en) or f"field_{n + 1}"
        seen[base] = seen.get(base, 0) + 1
        f.id = base if seen[base] == 1 else f"{base}_{seen[base]}"
        if f.options and form_language != "en" and client is not None:
            for o in f.options:  # keep the printed text; the English gloss helps matching spoken answers
                o.text = o.text.strip()


def detect_fields(page: Image.Image, client: BodhanClient) -> FormSchema:
    """Prepared page (see ingest.prepare) -> FormSchema."""
    gray = cv2.cvtColor(np.array(page), cv2.COLOR_RGB2GRAY)
    st = find_structure(gray)
    clean = Image.fromarray(clean_page(st.text_mask)).convert("RGB")
    ocr, _scale, attempt, notes = ocr_page(client, page, clean, st.rows)
    lines, ys = ocr_lines(ocr, _scale)
    lang = detect_language(lines)
    pairs = align(lines, st.rows, ys)
    fields, h_page = build_fields(lines, st, pairs)
    finalise(fields, client, lang)
    return FormSchema(width=page.width, height=page.height, form_language=lang, text_height=h_page,
                      fields=fields, ocr_attempt=attempt, ocr_notes=notes)
