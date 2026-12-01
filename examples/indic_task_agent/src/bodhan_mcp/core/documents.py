"""PDF pages and images, prepared for Indic-OCR (one image per request).

PDF text layers are deliberately ignored: every page is rasterised and read by
Indic-OCR, because the rules route all document text extraction through it and
Indian-script text layers are often garbled by legacy font encodings.
"""

from __future__ import annotations

import io
import re
import threading
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from ..errors import ErrorCode, ToolFailure

_PDFIUM_LOCK = threading.Lock()  # pdfium is not thread-safe


def _open_pdf(path: Path) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        message = str(exc)
        hint = "Check that the file is a valid PDF."
        if "password" in message.lower():
            hint = "The PDF is password-protected; remove the password and try again."
        raise ToolFailure(ErrorCode.MEDIA_DECODE_FAILED, f"Could not open {path.name}: {message}", hint=hint) from exc


def pdf_page_count(path: Path) -> int:
    with _PDFIUM_LOCK:
        pdf = _open_pdf(path)
        try:
            return len(pdf)
        finally:
            pdf.close()


def render_pdf_page(path: Path, index: int, dpi: int, max_side: int) -> Image.Image:
    with _PDFIUM_LOCK:
        pdf = _open_pdf(path)
        try:
            page = pdf[index]
            try:
                width_pt, height_pt = page.get_size()
                scale = min(dpi / 72, max_side / max(width_pt, height_pt, 1))
                return page.render(scale=scale).to_pil()
            finally:
                page.close()
        finally:
            pdf.close()


def parse_page_spec(spec: str | None, total: int) -> list[int]:
    """'1-3,5' -> [0, 1, 2, 4] (0-based, de-duplicated, in order). None/'all' -> every page."""
    if spec is None or str(spec).strip().lower() in {"", "all", "*"}:
        return list(range(total))
    pages: list[int] = []
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*(?:-\s*(\d+)?)?", part)
        if not m:
            raise ToolFailure(
                ErrorCode.INVALID_ARGUMENT,
                f"Cannot read page range '{part}'.",
                hint="Use 1-based pages like '1-3,5' or 'all'.",
            )
        first = int(m[1])
        last = int(m[2]) if m[2] else (total if part.endswith("-") else first)
        if first < 1 or last > total or first > last:
            raise ToolFailure(
                ErrorCode.INVALID_ARGUMENT,
                f"Page range '{part}' is outside the document, which has {total} page(s).",
                hint=f"Use pages between 1 and {total}.",
            )
        for p in range(first - 1, last):
            if p not in pages:
                pages.append(p)
    if not pages:
        raise ToolFailure(ErrorCode.INVALID_ARGUMENT, "No pages selected.", hint="Use pages like '1-3,5' or 'all'.")
    return pages


def open_image(path: Path) -> Image.Image:
    try:
        img = Image.open(path)
        img.load()
        return img
    except Image.DecompressionBombError as exc:
        raise ToolFailure(ErrorCode.INPUT_TOO_LARGE, f"{path.name} has too many pixels to process safely.") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise ToolFailure(
            ErrorCode.UNSUPPORTED_FORMAT,
            f"Could not read {path.name} as an image.",
            hint="Supported images: PNG, JPEG, WebP, TIFF, BMP, GIF. Convert HEIC/AVIF photos to JPEG first.",
        ) from exc


def image_frame_count(img: Image.Image) -> int:
    return getattr(img, "n_frames", 1) or 1


def image_frames(img: Image.Image, indices: list[int]) -> list[Image.Image]:
    frames = []
    for i, frame in enumerate(ImageSequence.Iterator(img)):
        if i in indices:
            frames.append(frame.copy())
    return frames


def prepare_for_ocr(img: Image.Image, max_side: int, min_side: int = 1200) -> tuple[bytes, str, tuple[int, int]]:
    """Upright, RGB on white, sized for legibility; encoded as JPEG. Returns (bytes, mime, (w, h))."""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.split()[-1])
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")
    longest = max(img.size)
    if longest > max_side:
        scale = max_side / longest
    elif longest < min_side:
        scale = min(3.0, min_side / longest)  # small photos and screenshots read better enlarged
    else:
        scale = 1.0
    if scale != 1.0:
        img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, optimize=True)
    return buf.getvalue(), "image/jpeg", img.size
