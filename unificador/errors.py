from __future__ import annotations


class UnificadorError(Exception):
    pass


class DownloadError(UnificadorError):
    def __init__(self, url: str, message: str, *, status: int | None = None) -> None:
        super().__init__(f"{url} -> {message}")
        self.url = url
        self.status = status


class ImageConversionError(UnificadorError):
    pass


class DocxConversionError(UnificadorError):
    pass


class PdfBuildError(UnificadorError):
    pass
