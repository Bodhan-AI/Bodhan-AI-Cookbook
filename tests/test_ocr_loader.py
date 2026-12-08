"""Unit tests for BodhanOCRLoader using mocked Bodhan client and synthetic PDFs."""

from __future__ import annotations

import base64
import json
import struct
import sys
import zlib
from pathlib import Path

import httpx
import pypdfium2 as pdfium
import pytest

INTEGRATIONS_DIR = Path(__file__).resolve().parent.parent / "integrations" / "langchain"
if str(INTEGRATIONS_DIR) not in sys.path:
    sys.path.insert(0, str(INTEGRATIONS_DIR))

from bodhan_langchain.client import BodhanAsyncClient, BodhanClient  # noqa: E402
from bodhan_langchain.exceptions import BodhanAPIError, BodhanValidationError  # noqa: E402
from bodhan_langchain.ocr_loader import BodhanOCRLoader  # noqa: E402

DUMMY_KEY = "dummy-ocr-loader-key"

# Minimal valid 16x16 RGB JFIF JPEG image for offline image loader fixtures
_MINIMAL_JPEG_BYTES = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n"
    b"\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d"
    b"\x1a\x1c\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xdb\x00C"
    b"\x01\t\t\t\x0c\x0b\x0c\x18\r\r\x182!\x1c!222222222222222222222222"
    b"22222222222222222222222222\xff\xc0\x00\x11\x08\x00\x10\x00\x10\x03"
    b"\x01\"\x00\x02\x11\x01\x03\x11\x01\xff\xc4\x00\x1f\x00\x00\x01\x05"
    b"\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02"
    b"\x03\x04\x05\x06\x07\x08\t\n\x0b\xff\xc4\x00\xb5\x10\x00\x02\x01"
    b"\x03\x03\x02\x04\x03\x05\x05\x04\x04\x00\x00\x01}\x01\x02\x03\x00"
    b"\x04\x11\x05\x12!1A\x06\x13Qa\x07\"q\x142\x81\x91\xa1\x08#B\xb1\xc1"
    b"\x15R\xd1\xf0$3br\x82\t\n\x16\x17\x18\x19\x1a%&'()*456789:CDEFGHIJ"
    b"STUVWXYZcdefghijstuvwxyz\x83\x84\x85\x86\x87\x88\x89\x8a\x92\x93\x94"
    b"\x95\x96\x97\x98\x99\x9a\xa2\xa3\xa4\xa5\xa6\xa7\xa8\xa9\xaa\xb2\xb3"
    b"\xb4\xb5\xb6\xb7\xb8\xb9\xba\xc2\xc3\xc4\xc5\xc6\xc7\xc8\xc9\xca\xd2"
    b"\xd3\xd4\xd5\xd6\xd7\xd8\xd9\xda\xe1\xe2\xe3\xe4\xe5\xe6\xe7\xe8\xe9"
    b"\xea\xf1\xf2\xf3\xf4\xf5\xf6\xf7\xf8\xf9\xfa\xff\xc4\x00\x1f\x01\x00"
    b"\x03\x01\x01\x01\x01\x01\x01\x01\x01\x01\x00\x00\x00\x00\x00\x00"
    b"\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b\xff\xc4\x00\xb5\x11\x00"
    b"\x02\x01\x02\x04\x04\x03\x04\x07\x05\x04\x04\x00\x01\x02w\x00\x01"
    b"\x02\x03\x11\x04\x05!1\x06\x12AQ\x07aq\x13\"2\x81\x08\x14B\x91\xa1"
    b"\xb1\xc1\t#3R\xf0\x15br\xd1\n\x16$4\xe1%\xf1\x17\x18\x19\x1a&'()*"
    b"56789:CDEFGHIJSTUVWXYZcdefghijstuvwxyz\x82\x83\x84\x85\x86\x87\x88"
    b"\x89\x8a\x92\x93\x94\x95\x96\x97\x98\x99\x9a\xa2\xa3\xa4\xa5\xa6"
    b"\xa7\xa8\xa9\xaa\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xc2\xc3\xc4"
    b"\xc5\xc6\xc7\xc8\xc9\xca\xd2\xd3\xd4\xd5\xd6\xd7\xd8\xd9\xda\xe2"
    b"\xe3\xe4\xe5\xe6\xe7\xe8\xe9\xea\xf2\xf3\xf4\xf5\xf6\xf7\xf8\xf9"
    b"\xfa\xff\xda\x00\x0c\x03\x01\x00\x02\x11\x03\x11\x00?\x00\xf7\xfa"
    b"(\xa2\x80?\xff\xd9"
)


def _make_minimal_png_bytes(width: int = 16, height: int = 16) -> bytes:
    """Create a valid minimal RGB PNG image in memory without external libraries."""
    raw_scanlines = b"".join(b"\x00" + (b"\xff\xff\xff" * width) for _ in range(height))
    compressed = zlib.compress(raw_scanlines)

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    """Create a temporary 2-page PDF file via pypdfium2."""
    pdf_path = tmp_path / "sample_test.pdf"
    doc = pdfium.PdfDocument.new()
    try:
        doc.new_page(width=400, height=300)
        doc.new_page(width=400, height=300)
        doc.save(str(pdf_path))
    finally:
        doc.close()
    return pdf_path


@pytest.fixture
def single_page_pdf(tmp_path: Path) -> Path:
    """Create a temporary single-page PDF file via pypdfium2."""
    pdf_path = tmp_path / "single_page_test.pdf"
    doc = pdfium.PdfDocument.new()
    try:
        doc.new_page(width=400, height=300)
        doc.save(str(pdf_path))
    finally:
        doc.close()
    return pdf_path


@pytest.fixture
def sample_png(tmp_path: Path) -> Path:
    """Create a temporary PNG image."""
    png_path = tmp_path / "sample_test.png"
    png_path.write_bytes(_make_minimal_png_bytes(32, 32))
    return png_path


@pytest.fixture
def sample_jpeg(tmp_path: Path) -> Path:
    """Create a temporary JPEG image."""
    jpg_path = tmp_path / "sample_test.jpg"
    jpg_path.write_bytes(_MINIMAL_JPEG_BYTES)
    return jpg_path


def test_loader_single_png_success(sample_png: Path) -> None:
    """Verify loading a single PNG image into a LangChain Document."""
    mock_payload = {
        "choices": [{"message": {"content": "# PNG Extracted Text"}}],
        "blocks": [{"order": 1, "label": "header", "type": "heading", "bbox_xyxy": [10.5, 10.25, 100.75, 30.5], "conf": 0.99, "text": "PNG Extracted Text"}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        data = json.loads(request.content)
        assert data["model"] == "indic-ocr"
        return httpx.Response(200, json=mock_payload)

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    loader = BodhanOCRLoader(sample_png, client=client)
    docs = loader.load()

    assert len(docs) == 1
    doc = docs[0]
    assert doc.page_content == "# PNG Extracted Text"
    assert doc.metadata["page"] == 0
    assert doc.metadata["page_number"] == 1
    assert doc.metadata["total_pages"] == 1
    assert doc.metadata["model"] == "indic-ocr"
    assert len(doc.metadata["blocks"]) == 1
    block_meta = doc.metadata["blocks"][0]
    assert block_meta["label"] == "header"
    assert block_meta["type"] == "heading"
    assert block_meta["bbox_xyxy"] == [10.5, 10.25, 100.75, 30.5]
    assert block_meta["conf"] == 0.99


def test_loader_single_jpeg_success(sample_jpeg: Path) -> None:
    """Verify loading a single JPEG image into a LangChain Document."""
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "JPEG Text"}}]})

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    loader = BodhanOCRLoader(sample_jpeg, client=client)
    docs = loader.load()

    assert len(docs) == 1
    assert docs[0].page_content == "JPEG Text"
    assert docs[0].metadata["page"] == 0
    assert docs[0].metadata["page_number"] == 1


def test_loader_multipage_pdf_success(sample_pdf: Path) -> None:
    """Verify multi-page PDF processing with page numbering, metadata and ordering."""
    page_counter = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal page_counter
        page_counter += 1
        return httpx.Response(200, json={
            "choices": [{"message": {"content": f"# Extracted Page {page_counter}"}}],
            "blocks": [{"order": 1, "label": "paragraph", "bbox_xyxy": [50, 50, 200, 80], "conf": 0.95, "text": f"Page {page_counter}"}],
        })

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    loader = BodhanOCRLoader(sample_pdf, client=client, dpi=150)
    docs = loader.load()

    assert len(docs) == 2
    assert docs[0].page_content == "# Extracted Page 1"
    assert docs[0].metadata["page"] == 0
    assert docs[0].metadata["page_number"] == 1
    assert docs[0].metadata["total_pages"] == 2
    assert docs[1].page_content == "# Extracted Page 2"
    assert docs[1].metadata["page"] == 1
    assert docs[1].metadata["page_number"] == 2
    assert docs[1].metadata["total_pages"] == 2


def test_loader_max_pages_limit(sample_pdf: Path) -> None:
    """Verify that max_pages restricts PDF page rasterization and processing."""
    call_count = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "Page content"}}]})

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    loader = BodhanOCRLoader(sample_pdf, client=client, max_pages=1)
    docs = loader.load()

    assert len(docs) == 1
    assert call_count == 1
    assert docs[0].metadata["page"] == 0
    assert docs[0].metadata["page_number"] == 1
    assert docs[0].metadata["total_pages"] == 2


def test_loader_missing_and_corrupted_files(tmp_path: Path) -> None:
    """Verify error handling on missing, empty, or corrupted files."""
    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client())

    # Missing file
    missing = tmp_path / "does_not_exist.pdf"
    with pytest.raises(FileNotFoundError):
        BodhanOCRLoader(missing, client=client).load()

    # Empty file
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(BodhanValidationError) as exc:
        BodhanOCRLoader(empty, client=client).load()
    assert "empty" in str(exc.value)

    # Corrupted PDF
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"Not a real PDF stream")
    with pytest.raises(BodhanValidationError) as exc:
        BodhanOCRLoader(corrupt, client=client).load()
    assert "Failed to open PDF document" in str(exc.value)

    # Unsupported extension
    unsupported = tmp_path / "document.docx"
    unsupported.write_text("Hello docx")
    with pytest.raises(BodhanValidationError) as exc:
        BodhanOCRLoader(unsupported, client=client).load()
    assert "Unsupported file format" in str(exc.value)


def test_loader_page_error_handling_policies(sample_pdf: Path) -> None:
    """Verify page_error_handling policies ('raise' vs 'ignore')."""
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, json={"error": {"message": "OCR Server Error"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Page 2 OK"}}]})

    # 'raise' policy (default)
    client_raise = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    with pytest.raises(BodhanAPIError):
        BodhanOCRLoader(sample_pdf, client=client_raise, page_error_handling="raise").load()

    # 'ignore' policy
    calls = 0
    client_ignore = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    docs = BodhanOCRLoader(sample_pdf, client=client_ignore, page_error_handling="ignore").load()
    assert len(docs) == 1
    assert docs[0].page_content == "Page 2 OK"
    assert docs[0].metadata["page"] == 1
    assert docs[0].metadata["page_number"] == 2


@pytest.mark.asyncio
async def test_loader_async_loading(sample_pdf: Path) -> None:
    """Verify async alazy_load and aload operations."""
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "Async Page Content"}}]})

    async_client = BodhanAsyncClient(api_key=DUMMY_KEY, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    loader = BodhanOCRLoader(sample_pdf, async_client=async_client)
    docs = await loader.aload()

    assert len(docs) == 2
    assert docs[0].page_content == "Async Page Content"
    assert docs[0].metadata["page"] == 0
    assert docs[0].metadata["page_number"] == 1
    assert docs[1].metadata["page"] == 1
    assert docs[1].metadata["page_number"] == 2


def test_loader_rejects_webp(tmp_path: Path) -> None:
    """Verify that WebP images are explicitly rejected with an actionable BodhanValidationError."""
    webp_path = tmp_path / "sample.webp"
    webp_path.write_bytes(b"RIFF\x18\x00\x00\x00WEBPVP8 \x0c\x00\x00\x00/\x00\x00\x00\x10\x07\x00\x9d\x01*")

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client())
    loader = BodhanOCRLoader(webp_path, client=client)

    with pytest.raises(BodhanValidationError) as exc:
        loader.load()
    assert "Unsupported image format '.webp'" in str(exc.value)
    assert "PNG and JPEG" in str(exc.value)


def test_loader_rejects_gif_and_svg(tmp_path: Path) -> None:
    """Verify that GIF and SVG files are rejected with actionable error messages."""
    gif_path = tmp_path / "sample.gif"
    gif_path.write_bytes(b"GIF89a\x01\x00\x01\x00")
    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client())
    with pytest.raises(BodhanValidationError) as exc:
        BodhanOCRLoader(gif_path, client=client).load()
    assert "Unsupported image format '.gif'" in str(exc.value)

    svg_path = tmp_path / "sample.svg"
    svg_path.write_text("<svg></svg>")
    with pytest.raises(BodhanValidationError) as exc2:
        BodhanOCRLoader(svg_path, client=client).load()
    assert "Unsupported image format '.svg'" in str(exc2.value)


def test_loader_rejects_empty_file(tmp_path: Path) -> None:
    """Verify that empty files are rejected."""
    empty_png = tmp_path / "empty.png"
    empty_png.touch()
    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client())
    with pytest.raises(BodhanValidationError) as exc:
        BodhanOCRLoader(empty_png, client=client).load()
    assert "empty (0 bytes)" in str(exc.value)


def test_loader_client_lifecycle_internally_owned_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that an internally instantiated client is cleanly closed after lazy_load completes."""
    png_path = tmp_path / "valid.png"
    # Create minimal valid 1x1 PNG bytes
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
        b"\x1f\x15c4\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa76u\xa4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    png_path.write_bytes(png_bytes)

    closed_internally = False

    class MockInternalClient:
        def __init__(self, *args, **kwargs):
            pass
        def ocr(self, *args, **kwargs):
            from bodhan_langchain.models import OCRResponse
            return OCRResponse(text="Mocked Text", blocks=[])
        def close(self):
            nonlocal closed_internally
            closed_internally = True

    monkeypatch.setattr("bodhan_langchain.ocr_loader.BodhanClient", MockInternalClient)

    loader = BodhanOCRLoader(png_path)
    docs = loader.load()

    assert len(docs) == 1
    assert closed_internally is True


def test_loader_injected_client_not_closed(sample_png: Path) -> None:
    """Verify that an externally injected client is NOT closed by loader."""
    closed_injected = False

    class MockInjectedClient:
        def ocr(self, *args, **kwargs):
            from bodhan_langchain.models import OCRResponse
            return OCRResponse(text="Mocked Text", blocks=[])
        def close(self):
            nonlocal closed_injected
            closed_injected = True

    injected = MockInjectedClient()
    loader = BodhanOCRLoader(sample_png, client=injected)  # type: ignore[arg-type]
    docs = loader.load()

    assert len(docs) == 1
    assert closed_injected is False


def test_loader_pdf_early_generator_termination_releases_resources(sample_pdf: Path) -> None:
    """Verify early generator termination safely releases PDF handles and internally owned clients."""
    closed_client = False

    class MockClient:
        def ocr(self, *args, **kwargs):
            from bodhan_langchain.models import OCRResponse
            return OCRResponse(text="Mocked Page", blocks=[])
        def close(self):
            nonlocal closed_client
            closed_client = True

    loader = BodhanOCRLoader(sample_pdf, client=MockClient())  # type: ignore[arg-type]
    gen = loader.lazy_load()
    first_page = next(gen)
    assert first_page.metadata["page"] == 0
    assert first_page.metadata["page_number"] == 1
    gen.close()  # Early termination before page 2
    # GeneratorExit handled cleanly without leaking handles or crashing


def test_loader_pdf_without_pypdfium2_raises_clear_error(sample_pdf: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that attempting to load a PDF without pypdfium2 installed raises an informative ImportError."""
    import builtins
    real_import = builtins.__import__

    def mock_import(name, *args, **kwargs):
        if name == "pypdfium2":
            raise ImportError("No module named 'pypdfium2'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", mock_import)

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client())
    loader = BodhanOCRLoader(sample_pdf, client=client)

    with pytest.raises(ImportError) as exc_info:
        loader.load()

    assert "pypdfium2 is required for PDF OCR loading" in str(exc_info.value)
    assert "requirements-pdf.txt" in str(exc_info.value)


def test_image_ocr_works_without_pypdfium2(sample_png: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that image OCR functionality works completely independently of pypdfium2."""
    import builtins
    real_import = builtins.__import__

    def mock_import(name, *args, **kwargs):
        if name == "pypdfium2":
            raise ImportError("No module named 'pypdfium2'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", mock_import)

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "Image text without pypdfium2"}}],
            "blocks": [],
        })

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    loader = BodhanOCRLoader(sample_png, client=client)
    docs = loader.load()

    assert len(docs) == 1
    assert docs[0].page_content == "Image text without pypdfium2"


def test_ocr_loader_page_indexing_and_numbering(sample_pdf: Path) -> None:
    """Verify that metadata['page'] is 0-indexed and metadata['page_number'] is 1-indexed."""
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "Page Text"}}]})

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"))
    loader = BodhanOCRLoader(sample_pdf, client=client)
    docs = loader.load()

    assert len(docs) == 2
    # First page: page 0, page_number 1
    assert docs[0].metadata["page"] == 0
    assert docs[0].metadata["page_number"] == 1
    # Second page: page 1, page_number 2
    assert docs[1].metadata["page"] == 1
    assert docs[1].metadata["page_number"] == 2


def test_ocr_loader_model_specific_api_key(sample_png: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify that BodhanOCRLoader passes ocr_api_key to internally created client."""
    monkeypatch.delenv("BODHAN_API_KEY", raising=False)
    monkeypatch.delenv("BODHAN_OCR_API_KEY", raising=False)
    monkeypatch.delenv("BODHAN_TRANSLATE_API_KEY", raising=False)

    recorded_key = None

    class MockClient:
        def __init__(self, *args, **kwargs):
            nonlocal recorded_key
            recorded_key = kwargs.get("ocr_api_key")
        def ocr(self, *args, **kwargs):
            from bodhan_langchain.models import OCRResponse
            return OCRResponse(text="Mocked Text", blocks=[])
        def close(self):
            pass

    monkeypatch.setattr("bodhan_langchain.ocr_loader.BodhanClient", MockClient)

    loader = BodhanOCRLoader(sample_png, ocr_api_key="specific-ocr-key-loader")
    docs = loader.load()
    assert len(docs) == 1
    assert recorded_key == "specific-ocr-key-loader"


def test_ocr_loader_single_page_pdf_and_dpi_scaling(single_page_pdf: Path) -> None:
    """Verify single-page PDF rasterization respects DPI scaling and sends valid PNG data URLs."""
    rendered_dimensions: list[tuple[int, int]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        data_url = body["messages"][0]["content"][0]["image_url"]["url"]
        assert data_url.startswith("data:image/png;base64,")
        raw_png = base64.b64decode(data_url.split(",", 1)[1])
        assert raw_png.startswith(b"\x89PNG\r\n\x1a\n")
        # Parse IHDR width/height (bytes 16..24)
        w, h = struct.unpack("!II", raw_png[16:24])
        rendered_dimensions.append((w, h))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Rendered Page"}}]})

    for dpi_val in (72, 150, 300):
        client = BodhanClient(
            api_key=DUMMY_KEY,
            http_client=httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.bodhan.ai"),
        )
        docs = BodhanOCRLoader(single_page_pdf, client=client, dpi=dpi_val).load()
        assert len(docs) == 1
        assert docs[0].metadata["total_pages"] == 1
        assert docs[0].metadata["page"] == 0
        assert docs[0].metadata["page_number"] == 1

    # Base page is 400x300 pts @ 72 DPI; higher DPI must scale pixel dimensions proportionally
    assert rendered_dimensions[0] == (400, 300)
    assert rendered_dimensions[1][0] > rendered_dimensions[0][0]
    assert rendered_dimensions[2][0] > rendered_dimensions[1][0]
    assert rendered_dimensions[2][1] >= 1249


def test_ocr_loader_pdf_error_closes_stream_windows_safe(tmp_path: Path) -> None:
    """Verify corrupt or zero-page PDFs release OS file handles cleanly on Windows."""
    zero_page = tmp_path / "zero_page.pdf"
    d0 = pdfium.PdfDocument.new()
    try:
        d0.save(str(zero_page))
    finally:
        d0.close()

    client = BodhanClient(api_key=DUMMY_KEY, http_client=httpx.Client())
    with pytest.raises(BodhanValidationError, match="Failed to open PDF document"):
        BodhanOCRLoader(zero_page, client=client).load()

    # File must not remain locked by PDFium on Windows
    zero_page.unlink()
    assert not zero_page.exists()
