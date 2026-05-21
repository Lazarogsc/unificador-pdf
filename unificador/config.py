from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

A4_WIDTH_PX = 1654
A4_HEIGHT_PX = 2339
A4_WIDTH_PT = 595.276
A4_HEIGHT_PT = 841.890
A4_TOLERANCE_PT = 1.0

IMAGE_EXTENSIONS = frozenset({".jpeg", ".jpg", ".png"})
PDF_EXTENSIONS = frozenset({".pdf"})
DOCX_EXTENSIONS = frozenset({".docx"})
ACCEPTED_EXTENSIONS = IMAGE_EXTENSIONS | PDF_EXTENSIONS | DOCX_EXTENSIONS


@dataclass(frozen=True)
class Config:
    propostas_dir: Path = Path("propostas")
    output_dir: Path = Path("pdfs_finais")
    tmp_dir: Path = Path("tmp")

    max_workers: int = 5
    max_retries: int = 3
    retry_backoff: float = 1.0
    connect_timeout: float = 10.0
    read_timeout: float = 60.0
    max_download_bytes: int = 200 * 1024 * 1024
    user_agent: str = "unificador/1.0 (+batch-pdf-pipeline)"

    force: bool = False
    keep_tmp: bool = False

    errors_log: Path = field(default=Path("logs/errors.log"))

    @property
    def downloads_dir(self) -> Path:
        return self.tmp_dir / "downloads"

    @property
    def clean_links_dir(self) -> Path:
        return self.tmp_dir / "links_limpos"

    def with_overrides(self, **changes: object) -> "Config":
        return replace(self, **changes)
