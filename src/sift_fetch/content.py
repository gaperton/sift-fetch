"""Content-type dispatch from fetched bodies to the HTML and PDF extractors."""
from typing import Any

from .config import FetchError
from .html import extract
from .pdf import extract_pdf


def decode(ctype, body):
    """Decode an HTTP response body using its declared charset, falling back to UTF-8."""
    charset = "utf-8"
    if "charset=" in ctype:
        charset = ctype.split("charset=")[-1].split(";")[0].strip().strip('"') or "utf-8"
    try:
        return body.decode(charset, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def is_html(ctype, text) -> bool:
    """Determine whether a content type and decoded body represent HTML."""
    return "html" in ctype or (("xml" in ctype or not ctype) and "<html" in text[:2000].lower())


def from_raw(url, ctype, body) -> tuple[str, str, dict[str, Any]]:
    """Raw HTTP body -> (markdown, method, meta) by content type."""
    if "pdf" in ctype or b"%PDF-" in body[:1024]:
        return extract_pdf(body, url)
    text = decode(ctype, body)
    if is_html(ctype, text):
        return extract(text, url)
    if ctype.startswith("text/") or "json" in ctype or "xml" in ctype:
        return text.strip(), "raw", {}
    raise FetchError(f"unsupported content-type: {ctype or 'unknown'}")
