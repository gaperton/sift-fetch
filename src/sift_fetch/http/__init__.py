"""HTTP fetching: raw httpx fetch, SSRF guard, browser-escalation heuristics, per-host fetch
memory, response decoding, and the encapsulated Playwright browser path.

External modules import the public API from this package only; submodules are implementation
details.
"""
# Browser lifecycle and rendering.
from .browser import check, prefetch, render, start, stop, user_agent, watchdog

# Response decoding.
from .content import decode, is_html

# Plain HTTP fetching.
from .fetch import aclose, fetch_raw

# Browser-escalation heuristics.
from .heuristics import needs_browser, prose_len

# Per-host fetch memory.
from .memory import browser_outcome, memory

# SSRF guard.
from .ssrf import host_problem

__all__ = (
    # Browser lifecycle and rendering.
    "start",            # Start the Playwright driver and launch the Chromium browser.
    "stop",             # Close the browser and stop the Playwright driver.
    "user_agent",       # Return the User-Agent string of the launched browser.
    "render",           # Render a URL in Chromium and return a Page containing the DOM snapshot or raw download.
    "check",            # Probe the browser, relaunching it if needed, and return whether it is healthy.
    "watchdog",         # Periodically check and recover the browser while the server runs.
    "prefetch",         # Download Chromium and start and stop the browser once to verify it can launch.

    # Response decoding.
    "decode",           # Decode an HTTP response body using its declared charset, falling back to UTF-8.
    "is_html",          # Determine whether a content type and decoded body represent HTML.

    # Plain HTTP fetching.
    "fetch_raw",        # Fetch a URL over plain HTTP and return its final URL, content type, and body.
    "aclose",           # Close the shared HTTP client and release its connections.

    # Browser-escalation heuristics.
    "needs_browser",    # Return why a plain-HTTP extraction is insufficient and a browser is needed, or None.
    "prose_len",        # Count the characters of real prose in Markdown while ignoring headings and link/table stubs.

    # Per-host fetch memory.
    "browser_outcome",  # Classify whether a browser render helped compared with the plain-HTTP prose length.
    "memory",           # Process-wide domain memory that stores and persists per-host browser outcomes.

    # SSRF guard.
    "host_problem",     # Return why a host cannot be fetched safely or None if all its addresses are public.
)
