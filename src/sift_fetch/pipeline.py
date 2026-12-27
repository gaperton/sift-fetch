"""The per-URL fetch cascade and the Open WebUI document it produces.

Choosing and switching fetch methods lives here, outside http/: plain HTTP first, extraction,
heuristics, per-host memory, then Chromium when needed. The HTTP package only provides transport.
"""
import asyncio
import time
from typing import TYPE_CHECKING, Any, NamedTuple

from . import content
from .config import (FAST_PATH, MAX_CHARS, MIN_CHARS, URL_TIMEOUT, FetchError, log)
from .heuristics import needs_browser, prose_len
from .memory import browser_outcome

if TYPE_CHECKING:
    from .runtime import Runtime


class FetchResult(NamedTuple):
    final_url: str
    markdown: str
    extractor: str
    metadata: dict
    fetcher: str  # "http", "http-memory", "http-fallback", or "browser"


async def _extract_page(url, page, runtime: "Runtime") -> tuple[str, str, str, dict[str, Any]]:
    """Extract a rendered Page, preferring the cleaned DOM only when cleanup lost little."""
    if page.download is not None:
        final, ctype, body = page.download
        result = await asyncio.to_thread(content.from_raw, final, ctype, body, runtime)
        return (final, *result)
    if page.cleaned_html is not None:
        md, method, meta = await asyncio.to_thread(
            runtime.html.extract, page.cleaned_html, page.final_url, page.cleaned_text)
        removed = len(page.text) - len(page.cleaned_text)
        if removed > 0.5 * len(md):
            o_md, o_method, o_meta = await asyncio.to_thread(
                runtime.html.extract, page.html, page.final_url, page.text)
            if len(md) < 0.5 * len(o_md):
                log.info("%s: overlay cleanup dropped content (%d -> %d), using original",
                         url, len(o_md), len(md))
                md, method, meta = o_md, o_method, o_meta
    else:
        md, method, meta = await asyncio.to_thread(
            runtime.html.extract, page.html, page.final_url, page.text)
    if page.status >= 400 and len(md) < MIN_CHARS:
        raise FetchError(f"HTTP {page.status}")
    return page.final_url, md, method, meta


async def _extract_http(fetched, runtime: "Runtime") -> tuple[tuple[str, str, str, dict[str, Any]], bool]:
    """Extract a raw HTTP response -> ((final, md, method, meta), is_html)."""
    text = content.decode(fetched.content_type, fetched.body)
    if not content.is_html(fetched.content_type, text):
        result = await asyncio.to_thread(content.from_raw, fetched.final_url, fetched.content_type, fetched.body,
                                         runtime)
        return (fetched.final_url, *result), False
    md, method, meta = await asyncio.to_thread(runtime.html.extract, text, fetched.final_url)
    return (fetched.final_url, md, method, meta), True


async def fetch_page(url, runtime: "Runtime"):
    """Cascade over one URL; returns FetchResult with fetcher http*/browser."""
    t0 = time.monotonic()
    hint = runtime.memory.hint(url)
    if FAST_PATH and hint != "skip_http":
        fetched = await asyncio.wait_for(runtime.http.fetch(url), URL_TIMEOUT)
        if fetched.fetcher == "browser":
            runtime.memory.record(url, "http_fails")
            return FetchResult(*await _extract_page(url, fetched.page, runtime), "browser")
        fast_result, is_html = await _extract_http(fetched, runtime)
        if fetched.browser_failed:
            if fetched.escalation != "anti-bot page" and prose_len(fast_result[1]) >= 200:
                runtime.memory.record(url, "useless")
                return FetchResult(*fast_result, "http-fallback")
            raise FetchError(fetched.browser_failed)
        if not is_html:
            return FetchResult(*fast_result, "http")
        why = needs_browser(fast_result[1])
        if not why:
            if not (hint == "browser" and prose_len(fast_result[1]) < 3000):
                return FetchResult(*fast_result, "http")
            why, fallback = "domain memory: the browser got more here", fast_result
        else:
            fallback = fast_result if why != "anti-bot page" and prose_len(fast_result[1]) >= 200 else None
            if hint == "http" and fallback is not None:
                log.info("     %s :: http (%s, but the browser did not help on this host)", url, why)
                return FetchResult(*fallback, "http-memory")
        log.info("     %s :: browser (%s)", url, why)
        try:
            fetched_b = await asyncio.wait_for(runtime.http.fetch(url, force_browser=True),
                                               URL_TIMEOUT - (time.monotonic() - t0))
            result = await _extract_page(url, fetched_b.page, runtime)
        except Exception as e:
            if fallback is None:
                raise
            log.info("     %s :: browser failed (%s), serving the static result", url,
                     (str(e) or type(e).__name__).splitlines()[0][:100])
            runtime.memory.record(url, "useless")
            return FetchResult(*fallback, "http-fallback")
        runtime.memory.record(url, browser_outcome(prose_len(fallback[1]) if fallback else None,
                                                   prose_len(result[1])))
        return FetchResult(*result, "browser")
    if FAST_PATH:
        log.info("     %s :: browser (domain memory: plain HTTP keeps failing on this host)", url)
    fetched_b = await asyncio.wait_for(runtime.http.fetch(url, force_browser=True), URL_TIMEOUT)
    result = await _extract_page(url, fetched_b.page, runtime)
    return FetchResult(*result, "browser")


async def to_document(url, runtime: "Runtime") -> dict[str, Any]:
    """{"page_content", "metadata"} for one URL; failures become empty content + metadata.error."""
    meta = {"source": url}
    t0 = time.monotonic()
    try:
        result = await asyncio.wait_for(fetch_page(url, runtime), URL_TIMEOUT + 5)
    except asyncio.TimeoutError:
        log.info("FAIL %s :: timeout", url)
        return {"page_content": "", "metadata": {**meta, "error": "timeout"}}
    except FetchError as e:
        log.info("FAIL %s :: %s", url, e)
        return {"page_content": "", "metadata": {**meta, "error": str(e)}}
    except Exception as e:  # browser crash etc.
        log.warning("FAIL %s :: %r", url, e)
        return {"page_content": "", "metadata": {**meta, "error": repr(e)[:300]}}
    md = result.markdown
    if MAX_CHARS and len(md) > MAX_CHARS:
        md = md[:MAX_CHARS]
    meta.update(result.metadata)
    meta["extractor"] = result.extractor
    meta["fetcher"] = result.fetcher
    if result.final_url != url:
        meta["final_url"] = result.final_url
    log.info("OK   %s :: %s/%s, %d chars, %.1fs", url, result.fetcher, result.extractor, len(md),
             time.monotonic() - t0)
    return {"page_content": md, "metadata": meta}
