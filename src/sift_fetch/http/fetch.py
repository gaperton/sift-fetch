"""Plain HTTP fetching (httpx, in-process): raw downloads for the HTML and PDF paths.

No Playwright involved, so these keep working even if the browser or its driver is down.
One shared client per HttpClient gives connection reuse across URLs; cookies never leak between
fetches (the shared jar refuses all cookies, each fetch keeps its own jar across its redirects).
Decoding and extraction are outside this module (content.py / html/ / pdf/).
"""
import asyncio
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.parse import urljoin, urlsplit

import httpx

from ..config import LOCALE, MAX_RAW_BYTES, NAV_TIMEOUT, FetchError
from .ssrf import host_problem

DEFAULT_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0.0.0 Safari/537.36")
MAX_REDIRECTS = 5


class HttpClient:
    def __init__(self):
        self._client: httpx.AsyncClient | None = None

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                http2=False,  # h2 hits protocol errors on some CDNs (The Guardian); HTTP/1.1 is enough
                verify=False,  # same as the browser path (ignore_https_errors)
                follow_redirects=False,  # redirects are followed by hand, SSRF-checking every hop
                cookies=httpx.Cookies(CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))),
                limits=httpx.Limits(max_connections=64, max_keepalive_connections=32, keepalive_expiry=30),
                headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                         "Accept-Language": f"{LOCALE},{LOCALE.split('-')[0]};q=0.9"},
            )
        return self._client

    async def aclose(self):
        """Close the shared HTTP client and release its connections."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch_raw(self, url, timeout=NAV_TIMEOUT, ua=DEFAULT_UA):
        """GET url -> (final_url, content_type, body). Raises FetchError for every failure.
        `timeout` caps the whole fetch, including redirects and a slowly trickling body."""
        try:
            async with asyncio.timeout(timeout):
                return await self._fetch(url, timeout, ua)
        except TimeoutError:
            raise FetchError(f"timeout after {timeout:g}s") from None
        except httpx.HTTPError as e:  # connect/TLS/protocol errors
            raise FetchError(f"network: {type(e).__name__}: {str(e)[:120]}") from None

    async def _fetch(self, url, timeout, ua):
        jar = httpx.Cookies()  # this fetch only
        for _ in range(MAX_REDIRECTS + 1):
            problem = await host_problem(urlsplit(url).hostname)
            if problem:
                raise FetchError(problem)
            req = self.client().build_request("GET", url, cookies=jar, headers={"User-Agent": ua},
                                              timeout=httpx.Timeout(timeout, connect=min(timeout, 5)))
            resp = await self.client().send(req, stream=True)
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
