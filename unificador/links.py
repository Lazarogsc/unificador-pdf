from __future__ import annotations

import logging
import re
from pathlib import Path

_URL_PATTERN = re.compile(r'https?://[^\s"\'<>]+')

log = logging.getLogger(__name__)


def extract_urls(text: str) -> list[str]:
    seen: set[str] = set()
    urls: list[str] = []
    for match in _URL_PATTERN.finditer(text):
        url = match.group(0).rstrip('.,;)>]"\'')
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def write_clean_links(source: Path, destination: Path) -> list[str]:
    urls = extract_urls(source.read_text(encoding="utf-8"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(urls) + ("\n" if urls else ""), encoding="utf-8")
    log.info("Cleaned %s -> %s (%d unique URLs)", source.name, destination.name, len(urls))
    return urls
