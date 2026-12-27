"""HTML path: extraction models, Markdown conversion, metadata, and table repair."""
from . import models as _models
from .extract import extract, html_text


def initialize():
    """Load the HTML extraction models."""
    _models.load()


def close():
    """Release the loaded HTML extraction models."""
    _models.close()


__all__ = (
    "initialize",   # Load the HTML extraction models.
    "close",        # Release the loaded HTML extraction models.
    "extract",      # Return the page's main-content Markdown, extraction method, and metadata.
    "html_text",    # Return the visible text of static HTML with line breaks at block elements.
)
