from typing import Literal

class PdfRuntime:
    def __init__(self, worker: object | None = ...) -> None: ...
    def inspect(self, data: bytes, ocr: bool = ...) -> tuple[str, dict[str, object]]: ...
    def text_layer(self, data: bytes) -> str: ...
    def mineru(
        self,
        data: bytes,
        ocr_mode: str | None = ...,
        pages: int | None = ...,
    ) -> tuple[str, dict[str, object]]: ...
    def extract_pdf(
        self,
        data: bytes,
        url: str = ...,
    ) -> tuple[str, Literal["pdf-inspector", "pdf-inspector-ocr", "pdf-inspector-text", "mineru"], dict[str, object]]:
        """PDF bytes -> (markdown, method, metadata). pdf-inspector first; MinerU when the first stage
        sees a scan, lost text, formulas or a damaged table (PDF_ENGINE=auto). When MinerU is missing,
        fails or the document is longer than PDF_MINERU_MAX_PAGES, the first stage's Markdown is served, or
        the plain text layer when the Markdown lost most of the text."""
    def close(self) -> None:
        """Stop the MinerU worker (service shutdown); the next PDF that needs it starts a new one."""

__all__ = ("PdfRuntime",)
