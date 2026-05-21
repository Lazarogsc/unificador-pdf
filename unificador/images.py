from __future__ import annotations

import io
import logging
from pathlib import Path

from PIL import ExifTags, Image

from .config import A4_HEIGHT_PX, A4_WIDTH_PX
from .errors import ImageConversionError

log = logging.getLogger(__name__)

_ORIENTATION_TAG = next(
    (k for k, v in ExifTags.TAGS.items() if v == "Orientation"), None
)

_ORIENTATION_ROTATION = {3: 180, 6: 270, 8: 90}


def _exif_orientation(image: Image.Image) -> int | None:
    if _ORIENTATION_TAG is None:
        return None
    try:
        exif = image.getexif()
    except Exception:
        return None
    return exif.get(_ORIENTATION_TAG) if exif else None


def _normalize_orientation(image: Image.Image) -> Image.Image:
    orientation = _exif_orientation(image)
    rotation = _ORIENTATION_ROTATION.get(orientation or 0)
    if rotation:
        image = image.rotate(rotation, expand=True)
    if image.width > image.height:
        image = image.rotate(90, expand=True)
    return image


def image_to_pdf_bytes(image_path: Path) -> bytes:
    try:
        with Image.open(image_path) as raw:
            raw.load()
            image = _normalize_orientation(raw).convert("RGB")

        image.thumbnail((A4_WIDTH_PX, A4_HEIGHT_PX), Image.Resampling.LANCZOS)

        page = Image.new("RGB", (A4_WIDTH_PX, A4_HEIGHT_PX), "white")
        x = (A4_WIDTH_PX - image.width) // 2
        y = (A4_HEIGHT_PX - image.height) // 2
        page.paste(image, (x, y))

        buffer = io.BytesIO()
        page.save(buffer, "PDF", resolution=200)
        return buffer.getvalue()
    except Exception as e:
        raise ImageConversionError(f"failed to convert {image_path}: {e}") from e
