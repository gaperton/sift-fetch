"""Content-type dispatch from fetched bodies to the HTML and PDF extractors."""
from .config import FetchError
from .html.extract import extract, html_text
from .http.content import decode, is_html
from .pdf.extract import extract_pdf


def from_raw(url, ctype, body):
    """Raw HTTP body -> (markdown, method, meta) by content type."""
    if "pdf" in ctype or b"%PDF-" in body[:1024]:
        return extract_pdf(body, url)
    text = decode(ctype, body)
    if is_html(ctype, text):
        return extract(text, url, html_text(text))
    if ctype.startswith("text/") or "json" in ctype or "xml" in ctype:
        return text.strip(), "raw", {}
    raise FetchError(f"unsupported content-type: {ctype or 'unknown'}")
