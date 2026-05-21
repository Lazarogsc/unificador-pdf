from __future__ import annotations

import logging
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config
from ..downloader import download_all
from ..pdfs import merge_sources_to_bytes
from .schemas import MergeRequest

log = logging.getLogger(__name__)

_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


class NoUrlsError(ValueError):
    """Nenhuma URL utilizável foi recebida no payload."""


class AllDownloadsFailedError(RuntimeError):
    """Todos os downloads falharam; não há nada para mesclar."""


@dataclass(frozen=True)
class _FileRef:
    """Vínculo entre uma URL e a categoria de origem, preservando a ordem."""

    category: str
    url: str


@dataclass(frozen=True)
class MergeResult:
    pdf_bytes: bytes
    filename: str
    pages: int
    total_files: int
    downloaded: int
    failed: int
    failures: list[dict[str, str]] = field(default_factory=list)


def _flatten(files: dict[str, list[str]]) -> list[_FileRef]:
    """Achata o dict de categorias em uma lista ordenada de URLs."""
    return [
        _FileRef(category=category, url=url)
        for category, urls in files.items()
        for url in urls
    ]


def _safe_filename(document: str, name: str) -> str:
    base = document.strip() or name.strip() or "documento"
    slug = _UNSAFE_FILENAME.sub("_", base).strip("_") or "documento"
    return f"{slug}.pdf"


def merge_documents(request: MergeRequest, config: Config) -> MergeResult:
    """Baixa todos os documentos do payload e devolve o PDF A4 unificado.

    A ordem das páginas segue a ordem das categorias em ``files`` e, dentro de
    cada categoria, a ordem das URLs. Downloads que falham são reportados em
    ``MergeResult.failures`` sem interromper a geração do PDF.
    """
    refs = _flatten(request.files)
    if not refs:
        raise NoUrlsError("nenhuma URL para processar")

    urls = [ref.url for ref in refs]
    log.info(
        "merge: document=%s, name=%s, %d arquivo(s)",
        request.document, request.name, len(urls),
    )

    config.tmp_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="merge_", dir=config.tmp_dir) as tmp:
        # download_all enumera as URLs com start=1 e devolve os resultados
        # ordenados por índice, então zip(refs, results) permanece alinhado.
        results = download_all(urls, Path(tmp), config)

        ordered_paths: list[Path] = []
        failures: list[dict[str, str]] = []
        for ref, result in zip(refs, results):
            if result.path is not None:
                ordered_paths.append(result.path)
            else:
                failures.append(
                    {
                        "category": ref.category,
                        "url": ref.url,
                        "error": result.error or "erro desconhecido",
                    }
                )

        if not ordered_paths:
            raise AllDownloadsFailedError(
                f"todos os {len(urls)} download(s) falharam"
            )

        # A mesclagem precisa ocorrer antes de o diretório temporário ser
        # removido, portanto permanece dentro do bloco `with`.
        pdf_bytes, pages = merge_sources_to_bytes(ordered_paths)

    return MergeResult(
        pdf_bytes=pdf_bytes,
        filename=_safe_filename(request.document, request.name),
        pages=pages,
        total_files=len(urls),
        downloaded=len(ordered_paths),
        failed=len(failures),
        failures=failures,
    )
