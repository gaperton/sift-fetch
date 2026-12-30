"""The extractor contract shared by HtmlRuntime and PdfRuntime.

Extractors are stateful: load() prepares their models or worker before the first extract(), and
close() releases them on shutdown. Both take fetched content and return (markdown, method, meta);
content.from_raw dispatches on content type. The protocol keeps the two call shapes interchangeable
and lets either runtime be replaced by another Extractor[T] without changing callers.
"""
from typing import Any, Protocol, TypeVar

T = TypeVar("T", contravariant=True)

Extraction = tuple[
    str,  # markdown: extracted content as Markdown text
    str,  # method: the extractor stage that produced it ("htmlsift", "pulpie", "mineru", ...)
    dict[str, Any],  # metadata: page fields merged into the output metadata (title, author, page_count, ...)
]


class Extractor(Protocol[T]):
    """Stateful extractor: load() before extract(), close() on shutdown."""

    def load(self) -> None:
        """Prepare the extractor's models or worker before the first extract()."""

    def extract(self, data: T, /, url: str) -> Extraction:
        """Turn fetched content into (markdown, method, metadata)."""

    def close(self) -> None:
        """Release the extractor's models or worker on shutdown."""
