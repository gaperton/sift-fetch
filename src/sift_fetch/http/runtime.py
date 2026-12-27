"""Lifecycle owner for HTTP fetching: the shared HTTP client, browser, watchdog, and fetch cascade."""
import asyncio
import subprocess
import sys

from ..config import CONCURRENCY, FAST_TIMEOUT, NAV_TIMEOUT, FetchError, log
from .browser import WATCHDOG_EVERY, BrowserManager, fetch_browser
from .fetch import DEFAULT_UA, HttpClient
from .heuristics import raw_needs_browser
from .service import Fetched, _looks_html


class HttpRuntime:
    def __init__(self) -> None:
        self.browser = BrowserManager()
        self.http = HttpClient()
        self.sem = asyncio.Semaphore(CONCURRENCY)  # pages rendered in parallel
        self._watchdog_task: asyncio.Task[None] | None = None

    async def fetch_raw(
        self,
        url: str,
        timeout: float = NAV_TIMEOUT,
        ua: str | None = None,
    ) -> tuple[str, str, bytes]:
        """GET url -> (final_url, content_type, body). Raises FetchError for every failure."""
        return await self.http.fetch_raw(url, timeout=timeout, ua=ua or self.browser.ua or DEFAULT_UA)

    async def fetch(self, url: str, force_browser: bool = False) -> Fetched:
        """Fetch url over plain HTTP, or via Chromium when force_browser is true.

        A transient HTTP failure or an obvious raw-HTML blocker (anti-bot, JS shell, consent wall, empty
        mount point) escalates to the browser. Returns a Fetched object whose `fetcher` reports whether
        HTTPX or the browser produced it."""
        if not force_browser:
            try:
                final, ctype, body = await self.fetch_raw(url, FAST_TIMEOUT)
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
                    page = await fetch_browser(url, self)
                    return Fetched(page.final_url, "browser", page=page)
                except Exception as e:
                    msg = (str(e) or type(e).__name__).splitlines()[0][:200]
                    log.warning("     %s :: browser failed after %s (%s)", url, reason, msg)
                    return Fetched(final, "http", ctype, body, browser_failed=msg, escalation=reason)
        page = await fetch_browser(url, self)
        return Fetched(page.final_url, "browser", page=page)

    async def start(self) -> None:
        """Start the browser and its watchdog."""
        if self.browser.pw is None:
            await self.browser.start()
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.create_task(self._watchdog())

    async def prefetch(self) -> None:
        """Download Chromium and launch it once, failing before a request if system libraries are missing."""
        await asyncio.to_thread(subprocess.run,
                                [sys.executable, "-m", "playwright", "install", "--no-shell", "chromium"],
                                check=True)
        try:
            await self.browser.start()
        finally:
            await self.browser.stop()

    async def close(self) -> None:
        """Stop the browser and its watchdog, then close the shared HTTP client."""
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            await asyncio.gather(self._watchdog_task, return_exceptions=True)
            self._watchdog_task = None
        await self.browser.stop()
        await self.http.aclose()

    async def check(self) -> bool:
        """Probe the browser, relaunching it if needed; returns whether it is healthy."""
        if not await self.browser.probe():
            try:
                await asyncio.wait_for(self.browser.get(), 20)
            except Exception as e:
                log.warning("browser recovery failed: %r", e)
        return self.browser.healthy()

    async def _watchdog(self):
        """Relaunch the browser when it (or the Playwright driver) has died, before a request finds out."""
        while True:
            await asyncio.sleep(WATCHDOG_EVERY)
            await self.check()
