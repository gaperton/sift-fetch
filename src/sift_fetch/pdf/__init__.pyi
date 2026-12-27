from typing import Literal

def extract_pdf(
    data: bytes,
    url: str = ...,
) -> tuple[str, Literal["pdf-inspector", "pdf-inspector-ocr", "pdf-inspector-text", "mineru"], dict[str, object]]:
    """PDF bytes -> (markdown, method, metadata). pdf-inspector first; MinerU when the first stage
    sees a scan, lost text, formulas or a damaged table (PDF_ENGINE=auto). When MinerU is missing,
    fails or the document is longer than PDF_MINERU_MAX_PAGES, the first stage's Markdown is served, or
    the plain text layer when the Markdown lost most of the text."""

def stop_mineru() -> None:
    """Stop the MinerU worker (service shutdown); the next PDF that needs it starts a new one."""

__all__ = ("extract_pdf", "stop_mineru")
