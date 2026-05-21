from __future__ import annotations

import io
import logging
from pathlib import Path

from pypdf import PageObject, PdfReader, PdfWriter, Transformation

from .config import (
    A4_HEIGHT_PT,
    A4_TOLERANCE_PT,
    A4_WIDTH_PT,
    DOCX_EXTENSIONS,
    IMAGE_EXTENSIONS,
    PDF_EXTENSIONS,
)
from .docs import docx_to_pdf_bytes
from .errors import PdfBuildError
from .images import image_to_pdf_bytes

log = logging.getLogger(__name__)


def _is_a4(page: PageObject) -> bool:
    width = float(page.mediabox.width)
    height = float(page.mediabox.height)
    return (
        abs(width - A4_WIDTH_PT) <= A4_TOLERANCE_PT
        and abs(height - A4_HEIGHT_PT) <= A4_TOLERANCE_PT
    )


def _fit_to_a4(page: PageObject) -> PageObject:
    if _is_a4(page):
        return page

    width = float(page.mediabox.width)
    height = float(page.mediabox.height)
    scale = min(A4_WIDTH_PT / width, A4_HEIGHT_PT / height)
    tx = (A4_WIDTH_PT - width * scale) / 2
    ty = (A4_HEIGHT_PT - height * scale) / 2

    canvas = PageObject.create_blank_page(width=A4_WIDTH_PT, height=A4_HEIGHT_PT)
    page.add_transformation(Transformation().scale(scale).translate(tx, ty))
    canvas.merge_page(page)
    return canvas


def _append_pdf(writer: PdfWriter, data: bytes | Path, *, normalize: bool) -> int:
    reader = PdfReader(data if isinstance(data, (str, Path)) else io.BytesIO(data))
    for page in reader.pages:
        writer.add_page(_fit_to_a4(page) if normalize else page)
    return len(reader.pages)


def _merge_into_writer(writer: PdfWriter, sources: list[Path]) -> int:
    total_pages = 0
    for source in sources:
        suffix = source.suffix.lower()
        try:
            if suffix in PDF_EXTENSIONS:
                total_pages += _append_pdf(writer, source, normalize=True)
            elif suffix in IMAGE_EXTENSIONS:
                pdf_bytes = image_to_pdf_bytes(source)
                total_pages += _append_pdf(writer, pdf_bytes, normalize=False)
            elif suffix in DOCX_EXTENSIONS:
                pdf_bytes = docx_to_pdf_bytes(source)
                total_pages += _append_pdf(writer, pdf_bytes, normalize=True)
            else:
                log.warning("skipping unsupported file: %s", source.name)
        except Exception as e:
            raise PdfBuildError(f"failed while appending {source.name}: {e}") from e
    return total_pages


def build_unified_pdf(sources: list[Path], output_path: Path) -> int:
    writer = PdfWriter()
    total_pages = _merge_into_writer(writer, sources)

    if total_pages == 0:
        raise PdfBuildError(f"no pages to write for {output_path.name}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as fh:
        writer.write(fh)

    log.info("wrote %s (%d pages)", output_path, total_pages)
    return total_pages


def merge_sources_to_bytes(sources: list[Path]) -> tuple[bytes, int]:
    """Mescla as fontes em um único PDF A4 e devolve (bytes, total_de_paginas)."""
    writer = PdfWriter()
    total_pages = _merge_into_writer(writer, sources)

    if total_pages == 0:
        raise PdfBuildError("no pages to merge")

    buffer = io.BytesIO()
    writer.write(buffer)
    log.info("merged %d source(s) into %d page(s)", len(sources), total_pages)
    return buffer.getvalue(), total_pages
