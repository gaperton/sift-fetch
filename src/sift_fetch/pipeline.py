"""The per-URL cascade and the Open WebUI document it produces.

Choosing and switching fetch methods lives here, outside http/: plain HTTP first, Playwright when
The browser-escalation heuristics or per-host memory ask for it. The fetch mechanics live in http/.
"""
import asyncio
import time
from typing import NamedTuple
from urllib.parse import urlsplit

from . import content
from .config import FAST_PATH, FAST_TIMEOUT, MAX_CHARS, MIN_CHARS, URL_TIMEOUT, FetchError, log
from .html import extract as html_extract
from .http.heuristics import needs_browser, prose_len
from .http import browser
from .http.fetch import fetch_raw
from .http.ssrf import host_problem
from .http.memory import browser_outcome, memory


class Fast(NamedTuple):
    result: tuple | None    # (final, md, method, meta) when good enough
    why: str | None         # else: why the browser should try
    fallback: tuple | None  # the static result to serve if the browser fails too
    http_failed: bool = False  # the request itself failed (403/429/5xx/timeout/network)
    html: bool = True       # False: PDF, JSON, plain text


async def fast_fetch(url, ua=None):
    """Plain HTTP + extraction -> Fast. fallback is None when there is nothing worth serving (e.g. an
    anti-bot page). Definitive failures (private address, DNS, 404/410, too large, unsupported type)
    raise."""
    try:
        final, ctype, body = await fetch_raw(url, FAST_TIMEOUT, ua)
    except FetchError as e:
        if e.status in (404, 410) or str(e).startswith(("blocked", "dns", "too ")):
            raise
        return Fast(None, str(e), None, http_failed=True)  # let the browser try
    text = content.decode(ctype, body)
    if not content.is_html(ctype, text):
        result = await asyncio.to_thread(content.from_raw, final, ctype, body)  # PDF/MinerU is blocking
        return Fast((final, *result), None, None, html=False)  # PDF, JSON, text
    full = html_extract.html_text(text)
    md, method, meta = await asyncio.to_thread(html_extract.extract, text, final, full)
    why = needs_browser(text, md, full)
    if not why:
        return Fast((final, md, method, meta), None, None)
    fallback = (final, md, method, meta) if why != "anti-bot page" and prose_len(md) >= 200 else None
    return Fast(None, why, fallback)


async def extract_rendered(url, page):
    """Extract a rendered Page, preferring the cleaned DOM only when cleanup lost little."""
    if page.cleaned_html is not None:
        md, method, meta = await asyncio.to_thread(
            html_extract.extract, page.cleaned_html, page.final_url, page.cleaned_text)
        removed = len(page.text) - len(page.cleaned_text)
        if removed > 0.5 * len(md):
            o_md, o_method, o_meta = await asyncio.to_thread(
                html_extract.extract, page.html, page.final_url, page.text)
            if len(md) < 0.5 * len(o_md):
                log.info("%s: overlay cleanup dropped content (%d -> %d), using original",
                         url, len(o_md), len(md))
                md, method, meta = o_md, o_method, o_meta
        return md, method, meta
    return await asyncio.to_thread(html_extract.extract, page.html, page.final_url, page.text)


async def render_page(url):
    """Render in the browser and extract; raw downloads (PDFs) go through content dispatch."""
    page = await browser.render(url)
    if page.download is not None:
        final, ctype, body = page.download
        result = await asyncio.to_thread(content.from_raw, final, ctype, body)
        return (final, *result)
    md, method, meta = await extract_rendered(url, page)
    if page.status >= 400 and len(md) < MIN_CHARS:
        raise FetchError(f"HTTP {page.status}")
    return page.final_url, md, method, meta


async def fetch_page(url):
    """Cascade: plain HTTP first (~1s), the browser only when that result is not usable, as decided
    by the heuristics and, for hosts seen before, by what the browser was worth there (memory.py).
    If the browser fails too (anti-bot block, timeout, crash), serve the static result when there
    is one: a thin page beats an error."""
    problem = await host_problem(urlsplit(url).hostname)
    if problem:
        raise FetchError(problem)
    t0 = time.monotonic()
    hint = memory.hint(url)
    fast, fallback = None, None
    if FAST_PATH and hint != "skip_http":
        fast = await fast_fetch(url, browser.user_agent())
        if fast.result:
            if not (hint == "browser" and fast.html and prose_len(fast.result[1]) < 3000):
                return (*fast.result, "http")
            why, fallback = "domain memory: the browser got more here", fast.result
        else:
            why, fallback = fast.why, fast.fallback
            if hint == "http" and fallback is not None:
                log.info("     %s :: http (%s, but the browser did not help on this host)", url, why)
                return (*fallback, "http-memory")
        log.info("     %s :: browser (%s)", url, why)
    elif FAST_PATH:
        log.info("     %s :: browser (domain memory: plain HTTP keeps failing on this host)", url)
    try:
        result = await asyncio.wait_for(render_page(url), URL_TIMEOUT - (time.monotonic() - t0))
    except Exception as e:
        if fallback is None:
            raise
        log.info("     %s :: browser failed (%s), serving the static result", url,
                 (str(e) or type(e).__name__).splitlines()[0][:100])
        memory.record(url, "useless")
        return (*fallback, "http-fallback")
    if fast is not None:
        memory.record(url, "http_fails" if fast.http_failed else
                      browser_outcome(prose_len(fallback[1]) if fallback else None, prose_len(result[1])))
    return (*result, "browser")


async def to_document(url):
    """{"page_content", "metadata"} for one URL; failures become empty content + metadata.error."""
    meta = {"source": url}
    t0 = time.monotonic()
    try:
        final, md, method, extra, fetcher = await asyncio.wait_for(fetch_page(url), URL_TIMEOUT + 5)
    except asyncio.TimeoutError:
        log.info("FAIL %s :: timeout", url)
        return {"page_content": "", "metadata": {**meta, "error": "timeout"}}
    except FetchError as e:
        log.info("FAIL %s :: %s", url, e)
        return {"page_content": "", "metadata": {**meta, "error": str(e)}}
    except Exception as e:  # browser crash etc.
        log.warning("FAIL %s :: %r", url, e)
        return {"page_content": "", "metadata": {**meta, "error": repr(e)[:300]}}
    if MAX_CHARS and len(md) > MAX_CHARS:
        md = md[:MAX_CHARS]
    meta.update(extra)
    meta["extractor"] = method
    meta["fetcher"] = fetcher
    if final != url:
        meta["final_url"] = final
    log.info("OK   %s :: %s/%s, %d chars, %.1fs", url, fetcher, method, len(md), time.monotonic() - t0)
    return {"page_content": md, "metadata": meta}
