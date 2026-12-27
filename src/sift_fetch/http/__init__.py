"""HTTP fetching: raw httpx fetch, SSRF guard, and the encapsulated Playwright browser path.

External modules import the public API from this package only; submodules are implementation
details. Extraction and fetch-method selection live outside this package.
"""
from .browser import close, initialize
from .service import fetch

__all__ = (
    "initialize",   # Start the browser and watchdog (or download and verify Chromium when prefetch=True).
    "close",        # Stop the browser and its watchdog, then close the shared HTTP client.
    "fetch",        # Fetch one URL via plain HTTP, or Chromium when forced or HTTP fails transitorily.
)
