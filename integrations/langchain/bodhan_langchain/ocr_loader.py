"""Bodhan OCR Document Loader for LangChain.

PDF rasterization uses pypdfium2 / Google PDFium (dual-licensed under Apache-2.0 and BSD-3-Clause).
"""

from __future__ import annotations

import logging
import struct
import zlib
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any, BinaryIO, Literal

from langchain_core.document_loaders import BaseLoader
from langchain_core.documents import Document

from .client import BodhanAsyncClient, BodhanClient
from .exceptions import BodhanValidationError
from .models import OCRBlock

logger = logging.getLogger(__name__)

# Bodhan indic-ocr accepts PNG and JPEG image formats
SUPPORTED_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg"})
PageErrorHandling = Literal["raise", "ignore", "warn"]


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    """Construct a single PNG chunk with 4-byte length, tag, payload, and CRC-32."""
    return (
        struct.pack("!I", len(data))
        + tag
        + data
        + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def _bitmap_to_png_bytes(bitmap: Any) -> bytes:
    """Encode a pypdfium2 PdfBitmap into compressed PNG bytes using Python stdlib.

    Supports grayscale ('L'), 24-bit ('RGB'/'BGR'), and 32-bit ('RGBA'/'RGBX'/'BGRA'/'BGRX')
    bitmap buffers without requiring external image encoding libraries.
    """
    width = int(bitmap.width)
    height = int(bitmap.height)
    stride = int(bitmap.stride)
    mode = str(getattr(bitmap, "mode", "RGB"))
    raw = bytes(bitmap.buffer)

    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid rendered bitmap dimensions: {width}x{height}")

    if mode == "L":
        color_type = 0
        src_channels = 1
        swap_rb = False
        drop_alpha = False
    elif mode in ("RGB", "BGR"):
        color_type = 2
        src_channels = 3
        swap_rb = mode == "BGR"
        drop_alpha = False
    elif mode in ("RGBA", "BGRA"):
        color_type = 6
        src_channels = 4
        swap_rb = mode == "BGRA"
        drop_alpha = False
    elif mode in ("RGBX", "BGRX"):
        color_type = 2
        src_channels = 4
        swap_rb = mode == "BGRX"
        drop_alpha = True
    else:
        raise ValueError(f"Unsupported rendered bitmap mode: {mode!r}")

    row_payload_len = width * src_channels
    raw_mv = memoryview(raw)
    scanlines: list[bytes] = []

    for y in range(height):
        start = y * stride
        row = raw_mv[start : start + row_payload_len]
        if drop_alpha:
            rgb = bytearray(width * 3)
            if swap_rb:
                rgb[0::3] = row[2::4]
                rgb[1::3] = row[1::4]
                rgb[2::3] = row[0::4]
            else:
                rgb[0::3] = row[0::4]
                rgb[1::3] = row[1::4]
                rgb[2::3] = row[2::4]
            scanlines.append(b"\x00" + bytes(rgb))
        elif swap_rb:
            out = bytearray(row)
            if src_channels == 3:
                out[0::3], out[2::3] = row[2::3], row[0::3]
            elif src_channels == 4:
                out[0::4], out[2::4] = row[2::4], row[0::4]
            scanlines.append(b"\x00" + bytes(out))
        else:
            scanlines.append(b"\x00" + bytes(row))

    compressed = zlib.compress(b"".join(scanlines), level=6)
    ihdr = struct.pack("!IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def _open_pdf_document(file_path: Path) -> tuple[Any, BinaryIO]:
    """Import pypdfium2, open the PDF via a binary file stream, and return (PdfDocument, stream).

    Opening through an explicit Python binary stream guarantees the OS file descriptor
    is closed immediately if PDFium raises during initialization (e.g. corrupt or 0-page PDF),
    preventing lingering file locks on Windows.
    """
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ImportError(
            "pypdfium2 is required for PDF OCR loading. "
            "Install it via `pip install -r requirements-pdf.txt` or `pip install pypdfium2`."
        ) from exc

    pdf_stream = open(file_path, "rb")  # noqa: SIM115
    try:
        pdf_doc = pdfium.PdfDocument(pdf_stream)
    except Exception as exc:
        pdf_stream.close()
        raise BodhanValidationError(f"Failed to open PDF document '{file_path}': {exc}") from exc

    return pdf_doc, pdf_stream


def _render_pdf_page_png(pdf_doc: Any, page_idx: int, dpi: int) -> bytes:
    """Render a single PDF page to PNG bytes at the specified DPI, freeing native handles."""
    scale = dpi / 72.0
    page = pdf_doc[page_idx]
    bitmap = None
    try:
        bitmap = page.render(scale=scale, rev_byteorder=True)
        return _bitmap_to_png_bytes(bitmap)
    finally:
        if bitmap is not None and hasattr(bitmap, "close"):
            bitmap.close()
        if hasattr(page, "close"):
            page.close()


class BodhanOCRLoader(BaseLoader):
    """Document loader that extracts Markdown and layout blocks using Bodhan indic-ocr.

    Supports single scanned images (PNG, JPEG) and multi-page PDF documents.
    Multi-page PDFs are rasterized page-by-page using pypdfium2 (PDFium) and sent as
    individual page OCR requests to Bodhan's OpenAI-compatible API.

    Each page is returned as a distinct LangChain `Document` containing:
        - `page_content`: Full extracted Markdown text.
        - `metadata`: Source file path, zero-indexed `page` index, one-indexed
          human-facing `page_number`, `total_pages`, model ID, truncation flag,
          and structured OCR layout blocks.

    Usage:
        ```python
        from bodhan_langchain import BodhanClient, BodhanOCRLoader

        loader = BodhanOCRLoader("scanned_notice.pdf", dpi=150)
        documents = loader.load()
        for doc in documents:
            print(f"Page {doc.metadata['page_number']} (index {doc.metadata['page']}): {doc.page_content[:100]}...")
        ```
    """

    def __init__(
        self,
        file_path: str | Path,
        client: BodhanClient | None = None,
        async_client: BodhanAsyncClient | None = None,
        api_key: str | None = None,
        ocr_api_key: str | None = None,
        dpi: int = 150,
        table_format: str = "markdown",
        max_pages: int | None = None,
        page_error_handling: PageErrorHandling = "raise",
        max_tokens: int | None = None,
    ) -> None:
        self.file_path = Path(file_path).resolve()
        self.dpi = dpi
        self.table_format = table_format
        self.max_pages = max_pages
        self.page_error_handling = page_error_handling
        self.max_tokens = max_tokens
        self.api_key = api_key
        self.ocr_api_key = ocr_api_key
        self._client = client
        self._async_client = async_client

        if self.dpi <= 0:
            raise BodhanValidationError("DPI must be a positive integer.", parameter="dpi")
        if self.max_pages is not None and self.max_pages <= 0:
            raise BodhanValidationError("max_pages must be a positive integer.", parameter="max_pages")
        if self.page_error_handling not in ("raise", "ignore", "warn"):
            raise BodhanValidationError(
                f"Invalid page_error_handling '{self.page_error_handling}'. Must be 'raise', 'ignore', or 'warn'.",
                parameter="page_error_handling",
            )

    def _get_client(self) -> tuple[BodhanClient, bool]:
        """Return a client instance and a boolean indicating whether it is owned internally."""
        if self._client is not None:
            return self._client, False
        effective_key = self.ocr_api_key or self.api_key
        return BodhanClient(api_key=self.api_key, ocr_api_key=effective_key), True

    def _get_async_client(self) -> tuple[BodhanAsyncClient, bool]:
        """Return an async client instance and a boolean indicating whether it is owned internally."""
        if self._async_client is not None:
            return self._async_client, False
        effective_key = self.ocr_api_key or self.api_key
        return BodhanAsyncClient(api_key=self.api_key, ocr_api_key=effective_key), True

    def _validate_file(self) -> str:
        """Validate that the file exists, is non-empty, and has a supported extension.

        Returns:
            The normalized lower-case extension (e.g. '.pdf', '.png').
        """
        if not self.file_path.exists():
            raise FileNotFoundError(f"File not found: '{self.file_path}'")
        if not self.file_path.is_file():
            raise BodhanValidationError(f"Path is not a regular file: '{self.file_path}'", parameter="file_path")
        if self.file_path.stat().st_size == 0:
            raise BodhanValidationError(f"File is empty (0 bytes): '{self.file_path}'", parameter="file_path")

        ext = self.file_path.suffix.lower()
        if ext in (".webp", ".gif", ".svg"):
            raise BodhanValidationError(
                f"Unsupported image format '{ext}' for file '{self.file_path.name}'. Bodhan indic-ocr accepts PNG and JPEG images only. "
                f"Please convert your image to PNG or JPEG before submission.",
                parameter="file_path",
            )
        if ext != ".pdf" and ext not in SUPPORTED_IMAGE_EXTENSIONS:
            supported = [".pdf"] + sorted(SUPPORTED_IMAGE_EXTENSIONS)
            raise BodhanValidationError(
                f"Unsupported file format '{ext}'. Supported formats: {', '.join(supported)}",
                parameter="file_path",
            )
        return ext

    def _blocks_to_metadata(self, blocks: list[OCRBlock]) -> list[dict[str, Any]]:
        """Convert OCRBlock instances into JSON-serializable dictionaries for LangChain metadata."""
        return [
            {
                "order": b.order,
                "label": b.label,
                "type": b.type,
                "bbox_xyxy": b.bbox_xyxy,
                "conf": b.conf,
                "text": b.text,
            }
            for b in blocks
        ]

    def _build_document(self, ocr_resp: Any, page_idx: int, page_num: int, total_pages: int) -> Document:
        """Construct a LangChain Document with standardized OCR provenance metadata."""
        return Document(
            page_content=ocr_resp.text,
            metadata={
                "source": str(self.file_path),
                "page": page_idx,
                "page_number": page_num,
                "total_pages": total_pages,
                "model": ocr_resp.model,
                "truncated": ocr_resp.truncated,
                "finish_reason": ocr_resp.finish_reason,
                "blocks": self._blocks_to_metadata(ocr_resp.blocks),
            },
        )

    def _validate_pdf_page_count(self, pdf_doc: Any) -> tuple[int, int]:
        """Validate PDF has >=1 page and return (total_doc_pages, pages_to_process)."""
        total_doc_pages = len(pdf_doc)
        if total_doc_pages == 0:
            raise BodhanValidationError(f"PDF document '{self.file_path}' has 0 pages.")
        pages_to_process = (
            min(total_doc_pages, self.max_pages)
            if self.max_pages is not None
            else total_doc_pages
        )
        return total_doc_pages, pages_to_process

    def lazy_load(self) -> Iterator[Document]:
        """Lazily load documents page-by-page.

        Yields:
            Document: LangChain Document for each page.
        """
        ext = self._validate_file()
        client, owns_client = self._get_client()

        try:
            if ext in SUPPORTED_IMAGE_EXTENSIONS:
                try:
                    ocr_resp = client.ocr(
                        self.file_path,
                        table_format=self.table_format,
                        max_tokens=self.max_tokens,
                    )
                except Exception as e:
                    if self.page_error_handling == "raise":
                        raise
                    if self.page_error_handling == "warn":
                        logger.warning(f"OCR failed for image '{self.file_path}': {e}")
                    return

                yield self._build_document(ocr_resp, page_idx=0, page_num=1, total_pages=1)
                return

            # PDF processing via pypdfium2 (PDFium)
            pdf_doc, pdf_stream = _open_pdf_document(self.file_path)
            try:
                total_doc_pages, pages_to_process = self._validate_pdf_page_count(pdf_doc)

                for page_idx in range(pages_to_process):
                    page_num = page_idx + 1
                    try:
                        png_bytes = _render_pdf_page_png(pdf_doc, page_idx, self.dpi)
                        if not png_bytes:
                            raise BodhanValidationError(f"Failed to rasterize page {page_num} of '{self.file_path}'")

                        ocr_resp = client.ocr(
                            png_bytes,
                            table_format=self.table_format,
                            max_tokens=self.max_tokens,
                        )
                        yield self._build_document(
                            ocr_resp,
                            page_idx=page_idx,
                            page_num=page_num,
                            total_pages=total_doc_pages,
                        )
                    except Exception as exc:
                        if self.page_error_handling == "raise":
                            raise
                        if self.page_error_handling == "warn":
                            logger.warning(f"Error processing page {page_num} of '{self.file_path}': {exc}")
            finally:
                if hasattr(pdf_doc, "close"):
                    pdf_doc.close()
                pdf_stream.close()
        finally:
            if owns_client:
                client.close()

    async def alazy_load(self) -> AsyncIterator[Document]:
        """Asynchronously and lazily load documents page-by-page."""
        ext = self._validate_file()
        async_client, owns_client = self._get_async_client()

        try:
            if ext in SUPPORTED_IMAGE_EXTENSIONS:
                try:
                    ocr_resp = await async_client.ocr(
                        self.file_path,
                        table_format=self.table_format,
                        max_tokens=self.max_tokens,
                    )
                except Exception as e:
                    if self.page_error_handling == "raise":
                        raise
                    if self.page_error_handling == "warn":
                        logger.warning(f"Async OCR failed for image '{self.file_path}': {e}")
                    return

                yield self._build_document(ocr_resp, page_idx=0, page_num=1, total_pages=1)
                return

            pdf_doc, pdf_stream = _open_pdf_document(self.file_path)
            try:
                total_doc_pages, pages_to_process = self._validate_pdf_page_count(pdf_doc)

                for page_idx in range(pages_to_process):
                    page_num = page_idx + 1
                    try:
                        png_bytes = _render_pdf_page_png(pdf_doc, page_idx, self.dpi)
                        if not png_bytes:
                            raise BodhanValidationError(f"Failed to rasterize page {page_num} of '{self.file_path}'")

                        ocr_resp = await async_client.ocr(
                            png_bytes,
                            table_format=self.table_format,
                            max_tokens=self.max_tokens,
                        )
                        yield self._build_document(
                            ocr_resp,
                            page_idx=page_idx,
                            page_num=page_num,
                            total_pages=total_doc_pages,
                        )
                    except Exception as exc:
                        if self.page_error_handling == "raise":
                            raise
                        if self.page_error_handling == "warn":
                            logger.warning(f"Error processing page {page_num} of '{self.file_path}': {exc}")
            finally:
                if hasattr(pdf_doc, "close"):
                    pdf_doc.close()
                pdf_stream.close()
        finally:
            if owns_client:
                await async_client.aclose()
