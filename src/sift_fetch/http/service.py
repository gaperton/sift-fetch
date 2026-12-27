"""Single-URL transport fetch result types and content-type helpers.

Markdown extraction and post-extraction checks live outside this package.
"""
from typing import NamedTuple


class Fetched(NamedTuple):
    final_url: str
    fetcher: str  # "http" or "browser"
    content_type: str = ""
    body: bytes = b""
    page: object | None = None
    browser_failed: str = ""
    escalation: str = ""


def _looks_html(ctype, body):
    return "html" in ctype or (("xml" in ctype or not ctype) and b"<html" in body[:2000].lower())
