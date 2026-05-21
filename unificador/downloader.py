from __future__ import annotations

import logging
import mimetypes
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import requests

from .config import ACCEPTED_EXTENSIONS, Config
from .errors import DownloadError
from .http import build_session

log = logging.getLogger(__name__)

_CHUNK = 64 * 1024
_CT_TO_EXT = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


@dataclass(frozen=True)
class DownloadResult:
    index: int
    url: str
    path: Path | None
    skipped: bool = False
    error: str | None = None


def _resolve_extension(url: str, content_type: str | None) -> str:
    if content_type:
        ext = _CT_TO_EXT.get(content_type.split(";", 1)[0].strip().lower())
        if ext:
            return ext
    ext = os.path.splitext(urlparse(url).path)[1].lower()
    if ext in ACCEPTED_EXTENSIONS:
        return ext
    guessed = mimetypes.guess_extension(content_type or "") or ".pdf"
    return guessed if guessed in ACCEPTED_EXTENSIONS else ".pdf"


def _download_one(
    session: requests.Session,
    index: int,
    url: str,
    destination_dir: Path,
    *,
    connect_timeout: float,
    read_timeout: float,
    max_bytes: int,
) -> DownloadResult:
    placeholder = destination_dir / f"{index:03d}"
    existing = next(
        (p for p in destination_dir.glob(f"{index:03d}.*") if p.suffix.lower() in ACCEPTED_EXTENSIONS),
        None,
    )
    if existing is not None:
        log.debug("skip %s (already downloaded as %s)", url, existing.name)
        return DownloadResult(index=index, url=url, path=existing, skipped=True)

    try:
        with session.get(url, stream=True, timeout=(connect_timeout, read_timeout)) as response:
            if response.status_code >= 400:
                raise DownloadError(url, f"HTTP {response.status_code}", status=response.status_code)

            content_type = response.headers.get("Content-Type")
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > max_bytes:
                raise DownloadError(url, f"file too large ({content_length} bytes)")

            extension = _resolve_extension(url, content_type)
            final_path = placeholder.with_suffix(extension)
            tmp_path = final_path.with_suffix(extension + ".part")

            written = 0
            with tmp_path.open("wb") as fh:
                for chunk in response.iter_content(chunk_size=_CHUNK):
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > max_bytes:
                        raise DownloadError(url, f"exceeded max size ({max_bytes} bytes)")
                    fh.write(chunk)

            tmp_path.replace(final_path)
            log.info("downloaded %s -> %s (%d bytes)", url, final_path.name, written)
            return DownloadResult(index=index, url=url, path=final_path)
    except DownloadError as e:
        log.warning("download failed: %s", e)
        return DownloadResult(index=index, url=url, path=None, error=str(e))
    except requests.RequestException as e:
        log.warning("download failed: %s -> %s", url, e)
        return DownloadResult(index=index, url=url, path=None, error=str(e))


def download_all(urls: list[str], destination_dir: Path, config: Config) -> list[DownloadResult]:
    destination_dir.mkdir(parents=True, exist_ok=True)
    session = build_session(
        user_agent=config.user_agent,
        max_retries=config.max_retries,
        backoff=config.retry_backoff,
    )

    results: list[DownloadResult] = []
    with session, ThreadPoolExecutor(
        max_workers=config.max_workers, thread_name_prefix="dl"
    ) as pool:
        futures = [
            pool.submit(
                _download_one,
                session,
                i,
                url,
                destination_dir,
                connect_timeout=config.connect_timeout,
                read_timeout=config.read_timeout,
                max_bytes=config.max_download_bytes,
            )
            for i, url in enumerate(urls, start=1)
        ]
        for future in as_completed(futures):
            results.append(future.result())

    results.sort(key=lambda r: r.index)
    successful = sum(1 for r in results if r.path is not None)
    failed = sum(1 for r in results if r.error is not None)
    log.info("downloads: %d ok, %d failed, %d total", successful, failed, len(results))
    return results
