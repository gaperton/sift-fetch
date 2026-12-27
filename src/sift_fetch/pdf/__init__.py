"""PDF path: pdf-inspector first stage and the MinerU worker process."""
from .extract import extract_pdf, stop_mineru

__all__ = (
    "extract_pdf",  # Transform PDF bytes to (Markdown, method, metadata).
    "stop_mineru",  # Stop the MinerU worker (service shutdown).
)
