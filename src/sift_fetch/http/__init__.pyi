from .service import Fetched as _Fetched

class HttpRuntime:
    async def start(self, prefetch: bool = ...) -> bool:
        """Start the browser and watchdog (or download and verify Chromium when prefetch=True)."""
    async def close(self) -> None:
        """Stop the browser and its watchdog, then close the shared HTTP client."""
    async def check(self) -> bool:
        """Probe the browser, relaunching it if needed; returns whether it is healthy."""
    async def fetch_raw(
        self,
        url: str,
        timeout: float = ...,
        ua: str | None = ...,
    ) -> tuple[str, str, bytes]:
        """GET url -> (final_url, content_type, body). Raises FetchError for every failure."""
    async def fetch(self, url: str, force_browser: bool = ...) -> _Fetched:
        """Fetch url over plain HTTP, or via Chromium when force_browser is true.

        A transient HTTP failure or an obvious raw-HTML blocker (anti-bot, JS shell, consent wall, empty
        mount point) escalates to the browser. Returns a Fetched object whose `fetcher` reports whether
        HTTPX or the browser produced it."""

__all__ = ("HttpRuntime",)
