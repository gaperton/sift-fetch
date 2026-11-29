"""The per-URL cascade and the Open WebUI document it produces."""
import asyncio
import time
from urllib.parse import urlsplit

from .browser import bm, render
from .config import FAST_PATH, MAX_CHARS, URL_TIMEOUT, FetchError, log
from .heuristics import prose_len
from .httpfetch import fast_fetch
from .memory import browser_outcome, memory
from .ssrf import host_problem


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
        fast = await fast_fetch(url, bm.ua)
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
        result = await asyncio.wait_for(render(url), URL_TIMEOUT - (time.monotonic() - t0))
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
