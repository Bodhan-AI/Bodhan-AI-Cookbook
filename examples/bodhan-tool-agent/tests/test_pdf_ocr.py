from pathlib import Path
from types import SimpleNamespace

import fitz
import pytest

from bodhan_mcp import server as S


@pytest.mark.asyncio
async def test_extract_text_ocr_multipage_pdf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pdf_path = tmp_path / "three_pages.pdf"
    doc = fitz.open()
    for i in range(1, 4):
        page = doc.new_page()
        page.insert_text((72, 72), f"Page {i} content")
    doc.save(pdf_path)
    doc.close()

    calls: list[int] = []

    class DummyClient:
        async def ocr(self, img_bytes: bytes, ext: str):
            calls.append(len(img_bytes))
            idx = len(calls)
            return {"text": f"OCR Page {idx}"}, SimpleNamespace(cost_inr=0.20, cache="miss")

    monkeypatch.setattr(S, "get_client", lambda: DummyClient())
    res = await S.extract_text_ocr(str(pdf_path), output_file="")
    assert res["ok"] is True
    assert res["pages"] == 3
    assert len(calls) == 3
    assert "OCR Page 1" in res["text"] and "OCR Page 3" in res["text"]
    assert res["cost_inr"] == pytest.approx(0.60)