"""Find the form's geometry with OpenCV: rules, tick boxes, comb cells, table cells, big boxes and text segments.

indic-ocr returns text in reading order but only coarse layout blocks, so everything about *where* things
are on the page comes from here. Thresholds assume a page normalised to ~1754 px on the long side.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .ingest import flatten_illumination
from .models import Box


@dataclass
class Structure:
    squares: list[Box] = field(default_factory=list)     # tick boxes and comb cells
    cells: list[Box] = field(default_factory=list)       # empty table cells (wide, one text line tall)
    big: list[Box] = field(default_factory=list)         # signature / photo / stamp boxes
    underlines: list[Box] = field(default_factory=list)
    rows: list[list[Box]] = field(default_factory=list)  # text segments, grouped into rows
    text_mask: np.ndarray | None = None                  # ink with all structure removed (white = ink)


def binarize(gray: np.ndarray) -> np.ndarray:
    flat = flatten_illumination(gray)
    return cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]


def _dedupe(boxes: list[Box], tol: int = 6) -> list[Box]:
    out: list[Box] = []
    for b in sorted(boxes, key=lambda b: (b.y1, b.x1)):
        if not any(abs(b.x1 - o.x1) < tol and abs(b.y1 - o.y1) < tol and abs(b.x2 - o.x2) < tol for o in out):
            out.append(b)
    return out


def _ruled_on_all_sides(binv: np.ndarray, x: int, y: int, w: int, h: int) -> bool:
    """A printed box has a straight, unbroken rule on every side of its hole.

    Letter counters fail this: in Devanagari the headline (shirorekha) and two stems close a
    rectangle-like hole, but its bottom is a curve or an opening, not a rule.
    """
    H, W = binv.shape
    if x < 4 or y < 4 or x + w + 4 > W or y + h + 4 > H:
        return False
    ink = binv > 0
    sides = [ink[y - 4:y + 1, x:x + w].any(axis=0), ink[y + h - 1:y + h + 4, x:x + w].any(axis=0),
             ink[y:y + h, x - 4:x + 1].any(axis=1), ink[y:y + h, x + w - 1:x + w + 4].any(axis=1)]
    return all(s.mean() >= 0.92 for s in sides)


def find_boxes(binv: np.ndarray) -> tuple[list[Box], list[Box], list[Box]]:
    """Empty rectangular holes, sorted into squares, table cells and big boxes."""
    H, W = binv.shape
    contours, _ = cv2.findContours(binv, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    squares, cells, big = [], [], []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w < 16 or h < 16 or w > 0.97 * W:
            continue
        inner = binv[y + 3:y + h - 3, x + 3:x + w - 3]
        if inner.size == 0 or inner.mean() / 255 > 0.06:  # must be empty inside
            continue
        if cv2.contourArea(c) < 0.85 * w * h:  # a rectangle, not the counter of a letter
            continue
        if not _ruled_on_all_sides(binv, x, y, w, h):
            continue
        b = Box(x - 2, y - 2, x + w + 2, y + h + 2)
        if 16 <= w <= 70 and 16 <= h <= 70 and 0.7 <= w / h <= 1.4:
            squares.append(b)
        elif 26 <= h <= 100 and w >= 2.2 * h:
            cells.append(b)
        elif h > 100 and w > 100:
            big.append(b)
    return _dedupe(squares), _dedupe(cells), _dedupe(big)


def find_structure(gray: np.ndarray) -> Structure:
    H, W = gray.shape
    binv = binarize(gray)
    squares, cells, big = find_boxes(binv)

    box_mask = np.zeros_like(binv)
    for b in squares:  # small boxes never contain printed text: blank them out entirely
        cv2.rectangle(box_mask, (b.x1 - 4, b.y1 - 4), (b.x2 + 4, b.y2 + 4), 255, -1)
    for b in cells + big:  # larger boxes: erase a band around the border only
        cv2.rectangle(box_mask, (b.x1, b.y1), (b.x2, b.y2), 255, 10)

    hline_all = cv2.morphologyEx(binv, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, W // 30), 1)))
    vline = cv2.morphologyEx(binv, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(40, H // 40))))
    underlines = []
    hline = np.zeros_like(binv)  # only accepted rules are erased from the text
    free = cv2.bitwise_and(hline_all, cv2.bitwise_not(box_mask))
    for c in cv2.findContours(free, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if w < 60 or h > 10:
            continue
        # Devanagari / Bengali headlines (shirorekha) are long strokes too, but letters hang below them.
        below = binv[y + h + 1:y + h + 9, x:x + w]
        if below.size and (below > 0).mean() > 0.2:
            continue
        underlines.append(Box(x, y, x + w, y + h))
        cv2.drawContours(hline, [c], -1, 255, -1)
    hline = cv2.bitwise_or(hline, cv2.bitwise_and(hline_all, box_mask))

    # dotted leaders ("Name ........") act like underlines: close small gaps on a thin row of dots
    closed = cv2.morphologyEx(binv, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1)))
    closed = cv2.morphologyEx(closed, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, W // 30), 1)))
    closed = cv2.bitwise_and(closed, cv2.bitwise_not(cv2.dilate(hline, np.ones((5, 5), np.uint8))))
    dots = np.zeros_like(binv)
    for c in cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(c)
        if w < 80 or h > 6:
            continue  # closed-up text rows are tall; leaders are a thin run
        band = binv[max(0, y - 4):y + h + 4, x:x + w]
        above = binv[max(0, y - 14):max(0, y - 5), x:x + w]
        below = binv[y + h + 5:y + h + 14, x:x + w]
        dots_n = cv2.connectedComponents(binv[max(0, y - 3):y + h + 3, x:x + w])[0] - 1
        # leaders: sparse ink (letters run 0.25+), many small dots, and white space above and below
        if not (0.04 < (band > 0).mean() < 0.2) or dots_n < w / 20:
            continue
        if (above > 0).mean() > 0.03 or (below > 0).mean() > 0.03:
            continue
        underlines.append(Box(x, y, x + w, y + h))
        cv2.rectangle(dots, (x - 2, y - 3), (x + w + 2, y + h + 3), 255, -1)

    structure = cv2.dilate(cv2.bitwise_or(cv2.bitwise_or(cv2.bitwise_or(hline, vline), box_mask), dots),
                           np.ones((3, 3), np.uint8))
    text = cv2.bitwise_and(binv, cv2.bitwise_not(structure))
    text = cv2.morphologyEx(text, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))  # drop specks
    return Structure(squares, cells, big, sorted(underlines, key=lambda b: (b.y1, b.x1)), text_rows(text), text)


def text_rows(text: np.ndarray) -> list[list[Box]]:
    """Rows of text segments. A segment is a run of words separated by small gaps."""
    proj = (text > 0).sum(axis=1)
    bands, start = [], None
    for y, v in enumerate(list(proj) + [0]):
        if v > 2 and start is None:
            start = y
        elif v <= 2 and start is not None:
            if y - start >= 8:
                bands.append((start, y))
            start = None
    merged: list[tuple[int, int]] = []
    for b in bands:  # rejoin bands split by a thin gap (matras, dots of i/j)
        if merged and b[0] - merged[-1][1] <= 3:
            merged[-1] = (merged[-1][0], b[1])
        else:
            merged.append(b)

    rows = []
    for y1, y2 in merged:
        band = text[y1:y2]
        h = y2 - y1
        words = cv2.dilate(band, cv2.getStructuringElement(cv2.MORPH_RECT, (max(5, h // 2), 1)))
        _, _, stats, _ = cv2.connectedComponentsWithStats(words)
        blobs = sorted((Box(int(s[0]), y1 + int(s[1]), int(s[0] + s[2]), y1 + int(s[1] + s[3]))
                        for s in stats[1:] if s[4] > 20), key=lambda b: b.x1)
        segs: list[Box] = []
        for b in blobs:
            if segs and b.x1 - segs[-1].x2 < 1.4 * h:
                segs[-1] = segs[-1].union(b)
            else:
                segs.append(b)
        if segs:
            rows.append(segs)
    return rows


def clean_page(text_mask: np.ndarray) -> np.ndarray:
    """Black text on white with every rule and box erased: what we send to OCR."""
    return 255 - text_mask
