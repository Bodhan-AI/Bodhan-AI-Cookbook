"""Stage 1: PDF -> page images -> indic-ocr -> content blocks per page.

    python ocr.py sample_data/SocialScience-SQP_hi.pdf

Each page's raw response is cached under outputs/cache/ocr/<sha256 of the PNG>.json,
so re-running a paper never pays for the same page twice.
"""

import base64
import hashlib
import io
import json
import sys
from pathlib import Path

import bodhan
import pypdfium2 as pdfium

CACHE = Path(__file__).parent / "outputs" / "cache" / "ocr"
DPI = 200  # the getting-started guide recommends 150-200
# Some pages fail at 200 dpi with 502 "the page was not transcribed" (Hindi Science p10) but read fine at 150.
FALLBACK_DPI = 150
# Page furniture. Dropped before parsing: a page number once came back as "$$ \frac{1}{4} = \frac{1}{4} $$".
# "Folio" is kept: OCR files some real content under it (a section heading, "अथवा", a question number).
SKIP_LABELS = {"Header", "Page-number", "Footer", "Footnote"}


def render(page: pdfium.PdfPage, dpi: int = DPI) -> bytes:
    buf = io.BytesIO()
    page.render(scale=dpi / 72).to_pil().save(buf, format="PNG")
    return buf.getvalue()


def _cache_path(png: bytes) -> Path:
    return CACHE / f"{hashlib.sha256(png).hexdigest()}.json"


def _save(png: bytes, result: dict) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    _cache_path(png).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def ocr_page(png: bytes) -> dict:
    """Raw indic-ocr response for one page, from cache when possible."""
    cached = _cache_path(png)
    if cached.exists():
        return json.loads(cached.read_text(encoding="utf-8"))
    data_url = "data:image/png;base64," + base64.b64encode(png).decode()
    body = {
        "model": "indic-ocr",
        "table_format": "html",  # keeps the number | question | marks columns of English papers apart
        "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": data_url}}]}],
    }
    result = bodhan.post("OCR", "/v1/chat/completions", json=body).json()
    _save(png, result)
    return result


def content_blocks(result: dict) -> list[dict]:
    """Blocks in reading order, without headers, footers and page numbers."""
    blocks = [b for b in result.get("blocks", []) if b.get("label") not in SKIP_LABELS and b.get("text", "").strip()]
    return sorted(blocks, key=lambda b: b["order"])


def ocr_document_page(page: pdfium.PdfPage) -> dict:
    """OCR one PDF page, falling back to a lower resolution when Bodhan can't read it."""
    png = render(page)
    try:
        return ocr_page(png)
    except bodhan.BodhanError as e:
        if e.status != 502:
            raise  # budget, auth and the like stop the run
    result = ocr_page(render(page, FALLBACK_DPI))
    _save(png, result)  # so the next run hits the cache instead of failing again at 200 dpi
    return result


def ocr_pdf(pdf_path: Path) -> list[dict]:
    """One entry per page: {"page", "blocks", "finish_reason"}, plus "error" when the page couldn't be read."""
    pages = []
    # ponytail: pages run one at a time (~2.5 s each); send a few in parallel if papers get long
    for n, page in enumerate(pdfium.PdfDocument(pdf_path), start=1):
        try:
            result = ocr_document_page(page)
        except bodhan.BodhanError as e:
            if e.status != 502:
                raise
            # Unreadable at both resolutions: keep going; the parser announces the missing page.
            pages.append({"page": n, "blocks": [], "finish_reason": None, "error": str(e)})
            continue
        pages.append({"page": n, "blocks": content_blocks(result), "finish_reason": result["choices"][0].get("finish_reason")})
    return pages


if __name__ == "__main__":
    pdf = Path(sys.argv[1])
    pages = ocr_pdf(pdf)
    out = Path(__file__).parent / "outputs" / pdf.stem / "pages.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
    for p in pages:
        labels = ", ".join(b["label"] for b in p["blocks"])
        if "error" in p:
            print(f"page {p['page']:2}: !! UNREADABLE ({p['error'][:120]})")
            continue
        flag = "" if p["finish_reason"] == "stop" else f"  !! finish_reason={p['finish_reason']}"
        print(f"page {p['page']:2}: {len(p['blocks'])} blocks ({labels}){flag}")
    print(f"-> {out}")
