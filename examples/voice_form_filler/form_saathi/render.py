"""Write answers onto the form image: the right box, the right size, a font for the right script."""
from __future__ import annotations

import io
import os
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, features

from . import config
from .models import Field, FormSchema

INK = (20, 40, 140)  # ballpoint blue

# Font candidates per script: recipe assets/fonts (Noto), Linux fonts-noto, macOS system fonts, Windows Nirmala UI.
FONTS = {
    "latin": ["NotoSans-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
              "C:/Windows/Fonts/arial.ttf"],
    "hi": ["NotoSansDevanagari-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
           "/System/Library/Fonts/Kohinoor.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "bn": ["NotoSansBengali-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansBengali-Regular.ttf",
           "/System/Library/Fonts/KohinoorBangla.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "ta": ["NotoSansTamil-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
           "/System/Library/Fonts/Supplemental/Tamil Sangam MN.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "te": ["NotoSansTelugu-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansTelugu-Regular.ttf",
           "/System/Library/Fonts/KohinoorTelugu.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "kn": ["NotoSansKannada-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansKannada-Regular.ttf",
           "/System/Library/Fonts/NotoSansKannada.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "ml": ["NotoSansMalayalam-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansMalayalam-Regular.ttf",
           "/System/Library/Fonts/Supplemental/Malayalam Sangam MN.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "gu": ["NotoSansGujarati-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansGujarati-Regular.ttf",
           "/System/Library/Fonts/KohinoorGujarati.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "pa": ["NotoSansGurmukhi-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansGurmukhi-Regular.ttf",
           "/System/Library/Fonts/Supplemental/Gurmukhi Sangam MN.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "or": ["NotoSansOriya-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansOriya-Regular.ttf",
           "/System/Library/Fonts/NotoSansOriya.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
    "ur": ["NotoNastaliqUrdu-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoNastaliqUrdu-Regular.ttf",
           "/System/Library/Fonts/NotoNastaliq.ttc", "C:/Windows/Fonts/Nirmala.ttf"],
}
FONT_DIRS = [Path(p) for p in os.environ.get("FORM_SAATHI_FONT_DIR", "").split(os.pathsep) if p] + \
            [config.RECIPE_DIR / "assets" / "fonts"]


def script_of(text: str) -> str:
    for ch in text:
        cp = ord(ch)
        for code, lo, hi in config.SCRIPT_RANGES:
            if lo <= cp <= hi:
                return code
    return "latin"


@lru_cache(maxsize=64)
def font_path(script: str) -> str | None:
    for cand in FONTS.get(script, FONTS["latin"]):
        paths = [d / cand for d in FONT_DIRS] if not os.path.isabs(cand) and ":" not in cand else [Path(cand)]
        for p in paths:
            if p.exists():
                return str(p)
    return None


def get_font(text: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = font_path(script_of(text))
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def shaping_ok() -> bool:
    """Indic scripts need Pillow built with libraqm for correct conjuncts and vowel signs."""
    return bool(features.check("raqm"))


def _fit(d: ImageDraw.ImageDraw, text: str, width: int, start: int, minimum: int = 11):
    size = start
    while size > minimum:
        font = get_font(text, size)
        if d.textlength(text, font=font) <= width:
            return font
        size -= 1
    return get_font(text, minimum)


def _wrap(d, words: list[str], width: int, font) -> tuple[str, list[str]]:
    """Take as many words as fit on one line."""
    line: list[str] = []
    for i, w in enumerate(words):
        if d.textlength(" ".join(line + [w]), font=font) > width and line:
            return " ".join(line), words[i:]
        line.append(w)
    return " ".join(line), []


def draw_field(d: ImageDraw.ImageDraw, f: Field, value: str, size: int) -> None:
    if not value:
        return
    if f.region_type == "checkbox":
        for o in f.options:
            if o.box and o.text.strip().lower() == value.strip().lower():
                x1, y1, x2, y2 = o.box
                w = max(3, (x2 - x1) // 8)
                d.line([(x1 + 5, (y1 + y2) // 2), ((x1 + x2) // 2 - 1, y2 - 6), (x2 - 3, y1 + 3)], fill=INK, width=w)
        return
    if f.region_type == "comb":
        chars = [c for c in value if not c.isspace() and c not in "/-.,"]
        for c, (x1, y1, x2, y2) in zip(chars, f.regions, strict=False):
            font = get_font(c, int((y2 - y1) * 0.68))
            d.text(((x1 + x2) / 2, (y1 + y2) / 2), c, font=font, fill=INK, anchor="mm")
        return
    if f.region_type == "box" or not f.regions:
        return
    words = value.split()
    for k, (x1, y1, x2, y2) in enumerate(f.regions):
        width = x2 - x1 - 10
        font = get_font(value, min(size, int((y2 - y1) * 0.85)))
        last = k == len(f.regions) - 1
        if last:
            line, words = " ".join(words), []
            font = _fit(d, line, width, font.size)
        else:
            line, words = _wrap(d, words, width, font)
        baseline = y2 - 3 if f.region_type == "line" else (y1 + y2) // 2
        d.text((x1 + 5, baseline), line, font=font, fill=INK, anchor="ls" if f.region_type == "line" else "lm")
        if not words:
            break


def render(page: Image.Image, schema: FormSchema, answers: dict[str, str]) -> Image.Image:
    out = page.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    size = max(14, int(schema.text_height * 1.2))
    for f in schema.fields:
        if f.include and f.id in answers:
            draw_field(d, f, answers[f.id], size)
    return out


def overlay(page: Image.Image, schema: FormSchema, highlight: str | None = None) -> Image.Image:
    """Debug / review view: label boxes (blue), answer regions (green), tick boxes (orange)."""
    out = page.convert("RGB").copy()
    d = ImageDraw.Draw(out)
    ok = lambda r: r and r[2] > r[0] and r[3] > r[1]  # noqa: E731
    for f in schema.fields:
        width = 5 if f.id == highlight else 2
        colour = (0, 90, 255) if f.include else (170, 170, 170)
        if ok(f.label_bbox):
            d.rectangle(f.label_bbox, outline=colour, width=width)
        for r in filter(ok, f.regions):
            d.rectangle(r, outline=(0, 160, 0) if f.include else (190, 190, 190), width=width)
        for o in f.options:
            if ok(o.box):
                d.rectangle(o.box, outline=(255, 120, 0), width=width)
    return out


def to_pdf(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PDF", resolution=150)
    return buf.getvalue()


def to_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
