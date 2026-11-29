"""Turn an upload (photo, scan or PDF) into one clean, upright page image at a known scale."""
from __future__ import annotations

import io
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

WORK_LONG_SIDE = 1754  # A4 at 150 DPI; the layout thresholds in regions.py assume this scale


def load_pages(data: bytes, filename: str = "") -> list[Image.Image]:
    """PNG/JPEG -> [page]; PDF -> one image per page (rendered at 150 DPI)."""
    if filename.lower().endswith(".pdf") or data[:4] == b"%PDF":
        import fitz  # PyMuPDF

        doc = fitz.open(stream=data, filetype="pdf")
        pages = []
        for page in doc:
            pix = page.get_pixmap(dpi=150)
            pages.append(Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB"))
        return pages
    img = Image.open(io.BytesIO(data))
    return [ImageOps.exif_transpose(img).convert("RGB")]


def load_path(path: str | Path) -> list[Image.Image]:
    p = Path(path)
    return load_pages(p.read_bytes(), p.name)


def normalise_scale(img: Image.Image) -> Image.Image:
    s = WORK_LONG_SIDE / max(img.size)
    if abs(s - 1) < 0.02:
        return img
    return img.resize((round(img.width * s), round(img.height * s)), Image.LANCZOS)


def flatten_illumination(gray: np.ndarray) -> np.ndarray:
    """Divide out shadows and uneven lighting from phone photos; keeps scans unchanged."""
    background = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (41, 41)))
    flat = cv2.divide(gray, background, scale=255)
    return flat


def estimate_skew(gray: np.ndarray) -> float:
    """Angle (degrees) that makes text rows and rules horizontal: maximise the row-projection variance."""
    small = cv2.resize(gray, None, fx=0.4, fy=0.4, interpolation=cv2.INTER_AREA)
    binv = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    h, w = binv.shape
    centre = (w / 2, h / 2)

    def score(angle: float) -> float:
        m = cv2.getRotationMatrix2D(centre, angle, 1.0)
        rot = cv2.warpAffine(binv, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
        return float(np.var(rot.sum(axis=1)))

    best = max(np.arange(-6, 6.01, 0.5), key=score)
    return float(max(np.arange(best - 0.5, best + 0.51, 0.1), key=score))


def deskew(img: Image.Image) -> tuple[Image.Image, float]:
    gray = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
    angle = estimate_skew(gray)
    if abs(angle) < 0.15:
        return img, 0.0
    rgb = np.array(img)
    h, w = gray.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    rot = cv2.warpAffine(rgb, m, (w, h), flags=cv2.INTER_CUBIC, borderValue=(255, 255, 255))
    return Image.fromarray(rot), angle


def prepare(img: Image.Image) -> tuple[Image.Image, dict]:
    """Scale to the working size and straighten. Returns the page and what was done to it."""
    img = normalise_scale(img.convert("RGB"))
    img, angle = deskew(img)
    return img, {"deskew_degrees": round(angle, 2), "size": img.size}
