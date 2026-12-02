"""Plain HTTP (httpx, in-process): the fast path and raw downloads (PDFs and other files).

No Playwright involved, so these keep working even if the browser or its driver is down.
One shared client gives connection reuse across URLs; cookies never leak between fetches
(the shared jar refuses all cookies, each fetch keeps its own jar across its redirects).
"""
import asyncio
from typing import NamedTuple
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urljoin, urlsplit

import httpx

from .config import FAST_TIMEOUT, LOCALE, MAX_RAW_BYTES, NAV_TIMEOUT, FetchError
from .extract import decode, extract, from_raw, html_text, is_html
from .heuristics import needs_browser, prose_len
from .ssrf import host_problem

DEFAULT_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0.0.0 Safari/537.36")
MAX_REDIRECTS = 5

_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            http2=False,  # h2 hits protocol errors on some CDNs (The Guardian); HTTP/1.1 is enough
            verify=False,  # same as the browser path (ignore_https_errors)
            follow_redirects=False,  # redirects are followed by hand, SSRF-checking every hop
            cookies=httpx.Cookies(CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))),
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32, keepalive_expiry=30),
            headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                     "Accept-Language": f"{LOCALE},{LOCALE.split('-')[0]};q=0.9"},
        )
    return _client


async def aclose():
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def fetch_raw(url, timeout=NAV_TIMEOUT, ua=None):
    """GET url -> (final_url, content_type, body). Raises FetchError for every failure.
    `timeout` caps the whole fetch, including redirects and a slowly trickling body."""
    try:
        async with asyncio.timeout(timeout):
            return await _fetch(url, timeout, ua or DEFAULT_UA)
    except TimeoutError:
        raise FetchError(f"timeout after {timeout:g}s") from None
    except httpx.HTTPError as e:  # connect/TLS/protocol errors
        raise FetchError(f"network: {type(e).__name__}: {str(e)[:120]}") from None


async def _fetch(url, timeout, ua):
    jar = httpx.Cookies()  # this fetch only
    for _ in range(MAX_REDIRECTS + 1):
        problem = await host_problem(urlsplit(url).hostname)
        if problem:
            raise FetchError(problem)
        req = client().build_request("GET", url, cookies=jar, headers={"User-Agent": ua},
                                     timeout=httpx.Timeout(timeout, connect=min(timeout, 5)))
        resp = await client().send(req, stream=True)
        try:
            jar.extract_cookies(resp)
            location = resp.headers.get("location")
            if 300 <= resp.status_code < 400 and location:
                url = urljoin(str(resp.url), location)
                continue
            if resp.status_code >= 400:
                raise FetchError(f"HTTP {resp.status_code}", resp.status_code)
            if int(resp.headers.get("content-length") or 0) > MAX_RAW_BYTES:
                raise FetchError(f"too large ({resp.headers['content-length']} bytes)")
            body = bytearray()
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) > MAX_RAW_BYTES:
                    raise FetchError(f"too large (> {MAX_RAW_BYTES} bytes)")
            return str(resp.url), resp.headers.get("content-type", "").lower(), bytes(body)
        finally:
            await resp.aclose()
    raise FetchError("too many redirects")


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
    text = decode(ctype, body)
    if not is_html(ctype, text):
        result = await asyncio.to_thread(from_raw, final, ctype, body)  # PDF/MinerU is blocking
        return Fast((final, *result), None, None, html=False)  # PDF, JSON, text
    full = html_text(text)
    md, method, meta = await asyncio.to_thread(extract, text, final, full)
    why = needs_browser(text, md, full)
    if not why:
        return Fast((final, md, method, meta), None, None)
    fallback = (final, md, method, meta) if why != "anti-bot page" and prose_len(md) >= 200 else None
    return Fast(None, why, fallback)
