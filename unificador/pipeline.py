from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .downloader import download_all
from .links import write_clean_links
from .pdfs import build_unified_pdf

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PropostaResult:
    name: str
    output: Path | None
    downloaded: int
    failed_downloads: int
    pages: int
    skipped: bool = False
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.output is not None


def process_proposta(source_txt: Path, config: Config) -> PropostaResult:
    name = source_txt.stem
    output_path = config.output_dir / f"{name}.pdf"
    log.info("processing proposta: %s", name)

    if output_path.exists() and not config.force:
        log.info("skip %s (already exists, use --force to rebuild)", output_path.name)
        return PropostaResult(
            name=name, output=output_path, downloaded=0, failed_downloads=0, pages=0, skipped=True
        )

    try:
        clean_txt = config.clean_links_dir / source_txt.name
        urls = write_clean_links(source_txt, clean_txt)
        if not urls:
            return PropostaResult(
                name=name, output=None, downloaded=0, failed_downloads=0, pages=0,
                error="no URLs found",
            )

        downloads_dir = config.downloads_dir / name
        results = download_all(urls, downloads_dir, config)

        successful = [r.path for r in results if r.path is not None]
        failed = sum(1 for r in results if r.error is not None)

        if not successful:
            return PropostaResult(
                name=name, output=None, downloaded=0, failed_downloads=failed, pages=0,
                error="all downloads failed",
            )

        pages = build_unified_pdf(successful, output_path)
        return PropostaResult(
            name=name, output=output_path, downloaded=len(successful),
            failed_downloads=failed, pages=pages,
        )
    except Exception as e:
        log.exception("proposta failed: %s", name)
        return PropostaResult(
            name=name, output=None, downloaded=0, failed_downloads=0, pages=0,
            error=str(e),
        )


def discover_propostas(config: Config, only: list[str] | None = None) -> list[Path]:
    config.propostas_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(config.propostas_dir.glob("*.txt"))
    if only:
        wanted = {n.lower() for n in only}
        files = [f for f in files if f.stem.lower() in wanted]
    return files


def run_batch(config: Config, only: list[str] | None = None) -> list[PropostaResult]:
    files = discover_propostas(config, only)
    if not files:
        log.warning("no .txt files found in %s", config.propostas_dir)
        return []

    config.output_dir.mkdir(parents=True, exist_ok=True)
    log.info("found %d proposta(s)", len(files))

    return [process_proposta(f, config) for f in files]
