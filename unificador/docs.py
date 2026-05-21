from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from docx2pdf import convert

from .errors import DocxConversionError

log = logging.getLogger(__name__)


def docx_to_pdf_bytes(docx_path: Path) -> bytes:
    try:
        with tempfile.TemporaryDirectory(prefix="docx2pdf_") as tmp:
            output_pdf = Path(tmp) / f"{docx_path.stem}.pdf"
            convert(str(docx_path), str(output_pdf))

            if not output_pdf.exists():
                raise DocxConversionError(
                    f"conversion produced no output for {docx_path}"
                )
            return output_pdf.read_bytes()
    except DocxConversionError:
        raise
    except Exception as e:
        raise DocxConversionError(f"failed to convert {docx_path}: {e}") from e
