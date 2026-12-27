from .service import Fetched as _Fetched

async def initialize(prefetch: bool = ...) -> bool:
    """Start the browser and watchdog (or download and verify Chromium when prefetch=True)."""

async def close() -> None:
    """Stop the browser and its watchdog, then close the shared HTTP client."""

async def fetch(url: str, force_browser: bool = ...) -> _Fetched:
    """Fetch url over plain HTTP, or via Chromium when force_browser is true.

    A transient HTTP failure or an obvious raw-HTML blocker (anti-bot, JS shell, consent wall, empty
    mount point) escalates to the browser. Returns a Fetched object whose `fetcher` reports whether
    HTTPX or the browser produced it."""

__all__ = ("initialize", "close", "fetch")
