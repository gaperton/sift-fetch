# sift_fetch.http

HTTP fetching mechanics: plain HTTP requests, Playwright browser rendering, SSRF protection,
browser-escalation heuristics, anti-bot markers, and per-host fetch memory. This package does not
do HTML/PDF extraction or decide the fetch cascade; those live in `html/`, `pdf/`, `content.py`,
and `pipeline.py`.

## Files

- `__init__.py` — Package docstring and the only public API external modules may import
  (see "Public API" below).
- `antibot.py` — Anti-bot marker constants shared by the browser path and heuristics:
  `CHALLENGE_TITLES`, `CHALLENGE_TEXT`, `HARD_BLOCK_TEXT`, and `HARD_BLOCK_HTML`.
- `browser.py` — Playwright/Chromium fetch path. Contains the `BrowserManager` lifecycle
  (start, probe, relaunch, stop), page-rendering helpers (`render`, `_render`, `snapshot`,
  `wait_settled`, `wait_challenge`, `hard_block`, `is_challenge`), overlay cleanup script,
  navigation/anti-bot waiting, the `Page` NamedTuple returned by `render()`, and the
  server-facing helpers `start`, `stop`, `user_agent`, `check`, `watchdog`, and `prefetch`.
  It returns DOM snapshots or raw non-HTML downloads and leaves extraction to callers.
- `content.py` — HTTP response byte decoding (`decode`, honoring the response charset with
  UTF-8 fallback) and HTML content-type sniffing (`is_html`).
- `fetch.py` — Plain HTTP using `httpx` (`fetch_raw`, `_fetch`, `client`, `aclose`). Handles
  manual redirect following with per-hop SSRF checks, per-fetch cookie isolation, timeouts,
  response size caps, and the shared `DEFAULT_UA`. No extraction or browser logic.
- `heuristics.py` — Decides whether a plain-HTTP result is usable or needs a browser:
  `needs_browser`, `prose_len`, JS app-shell/mount-point detection, script/consent/anti-bot
  detection, plus the anti-bot helpers `is_challenge_text` and `hard_block_marker`.
- `memory.py` — Per-host memory of whether the browser helped (`DomainMemory`, `memory`,
  `browser_outcome`, `host_key`). Records outcomes, computes `http` / `browser` / `skip_http`
  hints, and optionally persists them to a JSON file.
- `ssrf.py` — SSRF guard: `host_problem` and `host_allowed` resolve hostnames and only allow
  public IP addresses, with a short-lived DNS cache. `ALLOW_PRIVATE` disables the guard.

## Public API

External code imports only from `sift_fetch.http` (re-exported in `__init__.py` and listed in
`__all__`); submodule imports are internal to this package:

- Browser:
  - `start` — Start the Playwright driver and launch the Chromium browser.
  - `stop` — Close the browser and stop the Playwright driver.
  - `user_agent` — Return the User-Agent string of the launched browser.
  - `render` — Render a URL in Chromium and return a `Page` containing the DOM snapshot or raw download.
  - `check` — Probe the browser, relaunching it if needed, and return whether it is healthy.
  - `watchdog` — Periodically check and recover the browser while the server runs.
  - `prefetch` — Download Chromium and start and stop the browser once to verify it can launch.
- Response decoding:
  - `decode` — Decode an HTTP response body using its declared charset, falling back to UTF-8.
  - `is_html` — Determine whether a content type and decoded body represent HTML.
- Plain HTTP:
  - `fetch_raw` — Fetch a URL over plain HTTP and return its final URL, content type, and body.
  - `aclose` — Close the shared HTTP client and release its connections.
- Heuristics:
  - `needs_browser` — Return why a plain-HTTP extraction is insufficient and a browser is needed, or `None`.
  - `prose_len` — Count the characters of real prose in Markdown while ignoring headings and link/table stubs.
- Domain memory:
  - `browser_outcome` — Classify whether a browser render helped compared with the plain-HTTP prose length.
  - `memory` — Process-wide domain memory that stores and persists per-host browser outcomes.
- SSRF guard:
  - `host_problem` — Return why a host cannot be fetched safely or `None` if all its addresses are public.

## External dependencies

Third-party packages imported by this package (declared in `pyproject.toml`):

- `httpx` (`>=0.28,<0.31`) — `fetch.py` HTTP client.
- `playwright` (`>=1.65,<2`, `playwright.async_api`) — `browser.py` Chromium control.
- `lxml` (`>=5,<7`, `lxml.etree`, `lxml.html`) — `heuristics.py` HTML inspection.

Internal dependency outside this package:

- `sift_fetch.config` — settings and shared error/logging: `ALLOW_PRIVATE`, `CHALLENGE_WAIT`,
  `CLEANUP`, `CONCURRENCY`, `DOMAIN_MEMORY`, `DOMAIN_MEMORY_FILE`, `DOMAIN_TTL`,
  `FAST_MIN_CHARS`, `FIRST_SETTLE`, `IDLE_WAIT`, `LOCALE`, `MAX_RAW_BYTES`, `NAV_TIMEOUT`,
  `RICH_CHARS`, `SETTLE_MAX`, `FetchError`, and `log`.

Standard library modules used: `asyncio`, `http.cookiejar`, `ipaddress`, `json`, `os`, `re`,
`subprocess`, `sys`, `time`, `typing`, and `urllib.parse`.

The package is independent of `sift_fetch.html`, `sift_fetch.pdf`, `sift_fetch.content`, and
`sift_fetch.pipeline`; those modules import from `http`.
