# sift_fetch.http

HTTP fetching: plain HTTP requests, Playwright browser rendering, SSRF protection, raw-HTML
browser-escalation checks (anti-bot, JS shell, consent wall, empty mount points), and the
single-URL transport `fetch`. Extraction and Markdown-dependent heuristics live outside this
package.

## Files

- `__init__.py` — Package docstring and the only public API external modules may import
  (see "Public API" below).
- `antibot.py` — Anti-bot marker constants and checks shared internally by the browser path
  and raw heuristics: `CHALLENGE_TITLES`, `CHALLENGE_TEXT`, `HARD_BLOCK_TEXT`, `HARD_BLOCK_HTML`,
  `is_challenge_text`, and `hard_block_marker`.
- `runtime.py` — `HttpRuntime`: owns the browser manager, shared HTTP client, render semaphore,
  watchdog task, and the single-URL `fetch` cascade, with `start`/`close` lifecycle methods.
- `browser.py` — Playwright/Chromium fetch path: the `BrowserManager` (start, probe, relaunch,
  stop), `fetch_browser` and `_render`, page helpers (`snapshot`, `wait_settled`, `wait_challenge`,
  `hard_block`, `is_challenge`), the overlay cleanup script, and the `Page` NamedTuple.
- `fetch.py` — Plain HTTP using `httpx`: `HttpClient` (`fetch_raw`, `_fetch`, `client`, `aclose`).
  Handles manual redirect following with per-hop SSRF checks, per-fetch cookie isolation, timeouts,
  and response size caps.
- `heuristics.py` — Raw-HTML browser-escalation checks (`raw_needs_browser`): anti-bot and JS
  markers, JS mount-point state, SPA shell, consent walls, and raw text length.
- `service.py` — The `Fetched` result NamedTuple and `_looks_html`, shared by `runtime.py`.
- `ssrf.py` — SSRF guard: `host_problem` and `host_allowed` resolve hostnames and only allow
  public IP addresses, with a short-lived DNS cache. `ALLOW_PRIVATE` disables the guard.

## Public API

External code imports only from `sift_fetch.http` (re-exported in `__init__.py` and listed in
`__all__`); submodule imports are internal to this package:

- `HttpRuntime` — Owns the browser, HTTP client, watchdog, and fetch cascade. Create one (normally
  in `sift_fetch.runtime.Runtime`) and call `start()` / `close()`.
  - `start()` — Start the browser and watchdog.
  - `prefetch()` — Download Chromium and launch it once to verify system libraries.
  - `close()` — Stop the browser and its watchdog, then close the shared HTTP client.
  - `fetch(url, force_browser=False)` — Fetch one URL via plain HTTP, or Chromium when
    `force_browser=True` or raw-HTML checks require it.
  - `check()` — Probe/relaunch the browser and report whether it is healthy.

`fetch(url, force_browser=False)` returns a `Fetched` with `final_url`, `fetcher` (`http` or
`browser`), `content_type`, `body`, `page`, `browser_failed`, and `escalation`. When raw-HTML
checks escalate but Chromium fails, the raw HTTP result is returned with `browser_failed` and
`escalation` set so the caller can apply fallback policy.

## External dependencies

Third-party packages imported by this package (declared in `pyproject.toml`):

- `httpx` (`>=0.28,<0.31`) — `fetch.py` HTTP client.
- `playwright` (`>=1.65,<2`, `playwright.async_api`) — `browser.py` Chromium control.
- `lxml` (`>=5,<7`, `lxml.etree`, `lxml.html`) — `heuristics.py` raw HTML inspection.

Internal dependency outside this package:

- `sift_fetch.config` — settings, shared error, and logging: `ALLOW_PRIVATE`, `CHALLENGE_WAIT`,
  `CLEANUP`, `CONCURRENCY`, `FAST_MIN_CHARS`, `FAST_TIMEOUT`, `FIRST_SETTLE`, `IDLE_WAIT`,
  `LOCALE`, `MAX_RAW_BYTES`, `NAV_TIMEOUT`, `RICH_CHARS`, `SETTLE_MAX`, `FetchError`, and `log`.

Standard library modules used: `asyncio`, `http.cookiejar`, `ipaddress`, `re`, `subprocess`,
`sys`, `time`, `typing`, and `urllib.parse`.
