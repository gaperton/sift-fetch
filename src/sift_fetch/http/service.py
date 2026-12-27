"""Single-URL transport fetch: plain HTTP, with raw-HTML checks and browser escalation.

Markdown extraction and post-extraction checks live outside this package.
"""
from typing import NamedTuple

from ..config import FAST_TIMEOUT, FetchError, log
from .browser import fetch_browser
from .fetch import fetch_raw
from .heuristics import raw_needs_browser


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


async def fetch(url, force_browser=False):
    """Fetch url over plain HTTP, or via Chromium when force_browser is true.

    A transient HTTP failure or an obvious raw-HTML blocker (anti-bot, JS shell, consent wall, empty
    mount point) escalates to the browser. Returns a Fetched object whose `fetcher` reports whether
    HTTPX or the browser produced it."""
    if not force_browser:
        try:
            final, ctype, body = await fetch_raw(url, FAST_TIMEOUT)
        except FetchError as e:
            if e.status in (404, 410) or str(e).startswith(("blocked", "dns", "too ")):
                raise
            log.info("     %s :: http failed (%s), trying the browser", url, e)
        else:
            reason = None
            if _looks_html(ctype, body):
                reason = raw_needs_browser(body.decode("utf-8", "replace"))
            if not reason:
                return Fetched(final, "http", ctype, body)
            try:
                page = await fetch_browser(url)
                return Fetched(page.final_url, "browser", page=page)
            except Exception as e:
                msg = (str(e) or type(e).__name__).splitlines()[0][:200]
                log.warning("     %s :: browser failed after %s (%s)", url, reason, msg)
                return Fetched(final, "http", ctype, body, browser_failed=msg, escalation=reason)
    page = await fetch_browser(url)
    return Fetched(page.final_url, "browser", page=page)
