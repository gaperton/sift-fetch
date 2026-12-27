"""Playwright browser fetching: render the page in Chromium and return its DOM snapshot or raw download.

Everything Playwright-specific is encapsulated here: browser/driver lifecycle, navigation, waiting,
challenge handling, overlay cleanup, and lifecycle helpers used by the server. The fetch cascade,
Markdown extraction, and Markdown-dependent checks live outside (service.py, pipeline.py, html/).
"""
import asyncio
import subprocess
import sys
import time
from typing import NamedTuple
from urllib.parse import urlsplit

from playwright.async_api import Error as PWError
from playwright.async_api import TimeoutError as PWTimeout
from playwright.async_api import async_playwright

from ..config import (CHALLENGE_WAIT, CLEANUP, CONCURRENCY, FIRST_SETTLE, IDLE_WAIT, LOCALE, NAV_TIMEOUT,
                      RICH_CHARS, SETTLE_MAX, FetchError, log)
from .antibot import hard_block_marker, is_challenge_text
from .fetch import aclose, fetch_raw
from .ssrf import host_allowed, host_problem

BLOCKED_TYPES = {"image", "media", "font"}
ANTIBOT_STATUSES = (401, 403, 429, 503)  # often a JS challenge page that resolves itself

# ---------------------------------------------------------------- page scripts
CHALLENGE_JS = "(document.title + ' ' + (document.body ? document.body.innerText.slice(0, 1500) : '')).toLowerCase()"
TEXT_LEN_JS = "document.body ? document.body.innerText.length : 0"
# [visible text length, start of visible text, start of the HTML] for block-page detection
BLOCK_PROBE_JS = """() => [document.body ? document.body.innerText.length : 0,
  (document.title + ' ' + (document.body ? document.body.innerText.slice(0, 2000) : '')).toLowerCase(),
  document.documentElement.outerHTML.slice(0, 300000).toLowerCase()]"""

# Scroll down in steps (lazy loading / infinite lists), then back to the top.
SCROLL_JS = """async () => {
  const step = innerHeight, maxY = Math.min(document.body.scrollHeight, step * 15);
  for (let y = 0; y < maxY; y += step) { scrollTo(0, y); await new Promise(r => setTimeout(r, 150)); }
  scrollTo(0, 0);
}"""

# Remove cookie/consent banners, modals and large fixed overlays. Elements with a lot of
# text are kept, so a wrapper whose class merely mentions "consent" does not eat the page.
CLEANUP_JS = """() => {
  const SEL = ['#onetrust-consent-sdk', '#onetrust-banner-sdk', '#CybotCookiebotDialog',
    '.fc-consent-root', '#usercentrics-root', '#didomi-host', '.qc-cmp2-container',
    '[id^="sp_message_container"]', '#truste-consent-track', '#cmpbox', '.cmp-root',
    '[aria-modal="true"]', '[role="dialog"]', '[role="alertdialog"]', 'dialog',
    '[class*="cookie" i]', '[id*="cookie" i]', '[class*="consent" i]', '[id*="consent" i]',
    '[class*="gdpr" i]', '[id*="gdpr" i]', '[class*="paywall" i]', '[class*="modal" i]',
    '[class*="popup" i]', '[class*="newsletter" i]', 'iframe[src*="consent"]'];
  const KEEP = new Set([document.documentElement, document.body]);
  const small = e => (e.innerText || '').length < 3000;
  let n = 0;
  const kill = e => { if (!KEEP.has(e) && e.isConnected && small(e)) { e.remove(); n++; } };
  for (const s of SEL) { try { document.querySelectorAll(s).forEach(kill); } catch (_) {} }
  const vp = innerWidth * innerHeight;
  for (const e of document.querySelectorAll('body *')) {
    const pos = getComputedStyle(e).position;
    if (pos !== 'fixed' && pos !== 'sticky') continue;
    const r = e.getBoundingClientRect();
    if (r.width * r.height > vp * 0.3) kill(e);
  }
  for (const el of [document.documentElement, document.body]) {
    el.style.setProperty('overflow', 'auto', 'important');
    el.classList.remove('no-scroll', 'noscroll', 'modal-open');
  }
  return n;
}"""


# ---------------------------------------------------------------- browser lifecycle
class BrowserManager:
    def __init__(self):
        self.pw = None
        self.browser = None
        self.ua = None
        self.dead = False  # set when an operation proves the browser/driver gone
        self.lock = asyncio.Lock()

    async def start(self):
        self.pw = await async_playwright().start()
        await self._launch()

    async def _launch(self):
        assert self.pw is not None
        self.browser = await self.pw.chromium.launch(
            channel="chromium", headless=True,
            args=["--disable-dev-shm-usage", "--disable-gpu", "--no-first-run",
                  "--disable-blink-features=AutomationControlled"],
        )
        ctx = await self.browser.new_context()
        page = await ctx.new_page()
        self.ua = (await page.evaluate("navigator.userAgent")).replace("HeadlessChrome", "Chrome")
        await ctx.close()
        self.dead = False
        log.info("browser up: %s", self.ua)

    def healthy(self):
        # is_connected() alone lies when the Playwright driver process died: also check `dead`.
        return self.browser is not None and self.browser.is_connected() and not self.dead

    def mark_dead(self):
        self.dead = True

    async def probe(self):
        """Liveness check that actually talks to the browser (open + close a context)."""
        if not self.healthy():
            return False
        assert self.browser is not None
        try:
            ctx = await asyncio.wait_for(self.browser.new_context(), 5)
            await asyncio.wait_for(ctx.close(), 5)
            return True
        except Exception as e:
            log.warning("browser probe failed: %s", str(e).splitlines()[0][:120] if str(e) else repr(e))
            self.dead = True
            return False

    async def get(self):
        """The browser, relaunched if it died. If the Playwright driver itself died, relaunching
        through it fails too: then restart the driver and launch a fresh browser."""
        async with self.lock:
            if self.healthy():
                assert self.browser is not None
                return self.browser
            log.warning("browser not connected, relaunching")
            try:
                if self.browser:
                    await self.browser.close()
            except Exception:
                pass
            try:
                await self._launch()
            except Exception as e:
                log.warning("relaunch failed (%s), restarting the Playwright driver", str(e).splitlines()[0][:120])
                if self.pw is not None:
                    try:
                        await self.pw.stop()
                    except Exception:
                        pass
                self.pw = await async_playwright().start()
                await self._launch()
            assert self.browser is not None
            return self.browser

    async def stop(self):
        try:
            if self.browser:
                await self.browser.close()
        finally:
            if self.pw:
                await self.pw.stop()


bm = BrowserManager()
sem = asyncio.Semaphore(CONCURRENCY)  # pages rendered in parallel

WATCHDOG_EVERY = 30  # s


class Page(NamedTuple):
    """Fetched content: rendered DOM snapshots, or a raw non-HTML download."""
    final_url: str
    status: int = 0
    html: str | None = None
    text: str = ""
    cleaned_html: str | None = None
    cleaned_text: str = ""
    download: tuple[str, str, bytes] | None = None


# ---------------------------------------------------------------- lifecycle
_watchdog_task = None


async def initialize(prefetch=False):
    """Start the browser and watchdog (or download and verify Chromium when prefetch=True)."""
    global _watchdog_task
    if prefetch:
        await _prefetch()
        return True
    if bm.pw is None:
        await bm.start()
    if _watchdog_task is None or _watchdog_task.done():
        _watchdog_task = asyncio.create_task(_watchdog())
    return await check()


async def close():
    """Stop the browser and its watchdog, then close the shared HTTP client."""
    global _watchdog_task
    if _watchdog_task is not None:
        _watchdog_task.cancel()
        await asyncio.gather(_watchdog_task, return_exceptions=True)
        _watchdog_task = None
    await bm.stop()
    await aclose()


async def check():
    """Probe the browser, relaunching it if needed; returns whether it is healthy."""
    if not await bm.probe():
        try:
            await asyncio.wait_for(bm.get(), 20)
        except Exception as e:
            log.warning("browser recovery failed: %r", e)
    return bm.healthy()


async def _watchdog():
    """Relaunch the browser when it (or the Playwright driver) has died, before a request finds out."""
    while True:
        await asyncio.sleep(WATCHDOG_EVERY)
        await check()


async def _prefetch():
    """Download Chromium and launch it once, failing before a request if system libraries are missing."""
    await asyncio.to_thread(subprocess.run,
                            [sys.executable, "-m", "playwright", "install", "--no-shell", "chromium"],
                            check=True)
    await bm.start()
    await bm.stop()


async def route_handler(route, request):
    if request.resource_type in BLOCKED_TYPES:
        return await route.abort()
    sp = urlsplit(request.url)
    if sp.scheme in ("http", "https", "ws", "wss") and not await host_allowed(sp.hostname):
        log.info("blocked request to %s", sp.hostname)
        return await route.abort("blockedbyclient")
    await route.continue_()


# ---------------------------------------------------------------- page helpers
async def safe_eval(page, js):
    """evaluate() that survives a navigation in progress (returns None then)."""
    try:
        return await page.evaluate(js)
    except PWError as e:
        log.debug("evaluate failed: %s", str(e).splitlines()[0])
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
        except PWError:
            pass
        return None


async def is_challenge(page):
    head = await safe_eval(page, CHALLENGE_JS)
    if head is None:  # navigating, most likely away from the challenge
        return True
    return is_challenge_text(head)


async def wait_challenge(page, deadline):
    """Sit out anti-bot interstitials (Cloudflare & co.) that resolve by themselves, until deadline."""
    waited = False
    while time.monotonic() < deadline and await is_challenge(page):
        waited = True
        await asyncio.sleep(0.5)
    if waited:
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
        except PWError:
            pass
    return waited


async def hard_block(page, antibot_status):
    """Reason string if the page is an anti-bot block that won't resolve by waiting, else None."""
    probe = await safe_eval(page, BLOCK_PROBE_JS)
    if not probe:
        return None
    text_len, head, html = probe
    if not antibot_status and text_len >= 1000:  # a real page that merely embeds a captcha widget
        return None
    marker = hard_block_marker(head, html)
    if marker:
        return marker
    if antibot_status and text_len < 200:
        return "empty page"
    return None


async def wait_settled(page, max_s=None):
    """Wait until the page's visible text length is stable for ~1s (JS apps render late)."""
    deadline = time.monotonic() + (SETTLE_MAX if max_s is None else max_s)
    last, stable = -1, 0
    while time.monotonic() < deadline:
        cur = await safe_eval(page, TEXT_LEN_JS)
        if cur is not None and cur == last and cur > 0:
            stable += 1
            if stable >= 2:
                return
        else:
            stable = 0
        last = cur
        await asyncio.sleep(0.3)


async def snapshot(page, attempts=4):
    """(html, innerText). Retries when the page is still navigating (challenge redirects)."""
    for i in range(attempts):
        try:
            html = await page.content()
            text = await page.evaluate("document.body ? document.body.innerText : ''")
            return html, text
        except PWError as e:
            if i == attempts - 1 or "navigat" not in str(e):
                raise
            try:
                await page.wait_for_load_state("load", timeout=5000)
            except PWError:
                pass
            await wait_settled(page, max_s=3)
            await safe_eval(page, CLEANUP_JS)
    raise RuntimeError("page snapshot failed: no attempts")


# ---------------------------------------------------------------- render
DEAD_ERRORS = ("has been closed", "connection closed", "target closed", "browser closed",
               "browser has disconnected", "driver")


def _browser_gone(e):
    return any(m in str(e).lower() for m in DEAD_ERRORS)


async def fetch_browser(url):
    """Browser path with the concurrency limit. Returns a Page (DOM snapshot or raw download).
    If the browser or its driver turns out to be dead, restart it and retry once."""
    async with sem:
        try:
            return await _render(url)
        except (PWError, FetchError) as e:
            if not _browser_gone(e):
                raise
            log.warning("browser gone (%s), restarting and retrying %s", str(e).splitlines()[0][:80], url)
            bm.mark_dead()
            return await _render(url)


async def _render(url):
    problem = await host_problem(urlsplit(url).hostname)
    if problem:
        raise FetchError(problem)
    browser = await bm.get()
    ctx = await browser.new_context(
        user_agent=bm.ua, locale=LOCALE, viewport={"width": 1366, "height": 900},
        ignore_https_errors=True, service_workers="block", accept_downloads=False,
    )
    try:
        await ctx.route("**/*", route_handler)
        page = await ctx.new_page()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT * 1000)
        except PWError as e:
            msg = str(e)
            if "Download is starting" in msg or "net::ERR_ABORTED" in msg:
                final, ctype, body = await fetch_raw(url, ua=bm.ua)  # PDFs and other files
                return Page(final, download=(final, ctype, body))
            raise FetchError(msg.splitlines()[0])
        ctype = ((await resp.header_value("content-type")) or "").lower() if resp else ""
        if ctype and "html" not in ctype:
            final, ctype, body = await fetch_raw(url, ua=bm.ua)
            return Page(final, download=(final, ctype, body))
        status = resp.status if resp else 0
        if status >= 400 and status not in ANTIBOT_STATUSES:
            raise FetchError(f"HTTP {status}", status)
        antibot = status in ANTIBOT_STATUSES
        try:
            await page.wait_for_load_state("networkidle", timeout=IDLE_WAIT * 1000)
        except PWTimeout:
            pass
        deadline = time.monotonic() + CHALLENGE_WAIT  # one budget for all anti-bot waiting
        await wait_challenge(page, deadline)
        await wait_settled(page, max_s=FIRST_SETTLE)  # first paint / quick hydration
        reason = await hard_block(page, antibot)
        if reason:  # captcha / hard block / empty 4xx page: waiting longer won't help
            raise FetchError(f"blocked by anti-bot protection ({reason}, HTTP {status})", status)
        if (await safe_eval(page, TEXT_LEN_JS) or 0) < RICH_CHARS:
            # Thin page: give the JS app time, scroll to trigger lazy loading.
            await wait_settled(page)
            await safe_eval(page, SCROLL_JS)
            await wait_settled(page, max_s=3)
        if await wait_challenge(page, deadline):  # some challenges only show up after the first paint
            await wait_settled(page, max_s=4)
        if await is_challenge(page):
            raise FetchError("blocked by anti-bot challenge")
        final = page.url
        if not await host_allowed(urlsplit(final).hostname):  # redirect into the LAN
            raise FetchError("blocked: redirected to private address")
        html, text = await snapshot(page)
        cleaned_html = cleaned_text = None
        if CLEANUP and await safe_eval(page, CLEANUP_JS):  # cookie/consent banners, modals
            cleaned_html, cleaned_text = await snapshot(page)
        return Page(final, status, html, text, cleaned_html, cleaned_text or "")
    finally:
        await ctx.close()
