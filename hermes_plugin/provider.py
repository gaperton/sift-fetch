"""web_extract through sift-fetch: the managed local server (sidecar.py) or, with the service_url
setting, an existing server. One /crawl call per batch; the server fetches the URLs in parallel.

Extract-only: pair it with any search backend, e.g.

    web:
      search_backend: searxng
      extract_backend: sift-fetch
"""
from __future__ import annotations

import logging
import time
from typing import Any

from agent.web_search_provider import WebSearchProvider

from . import sidecar

logger = logging.getLogger(__name__)

START_WAIT = 60     # s to wait for the managed server to come up (models load in ~20 s)
CALL_BUDGET = 115   # s for the whole extract(); Hermes cancels it at web.extract_timeout (120 s);
                    # the server caps a URL at URL_TIMEOUT + 5 = 110 s (a long PDF through MinerU)


def _failed(urls: list[str], error: str) -> list[dict[str, Any]]:
    return [{"url": u, "title": "", "content": "", "raw_content": "", "error": error} for u in urls]


class SiftFetchProvider(WebSearchProvider):
    def __init__(self, ctx):
        self._ctx = ctx

    @property
    def name(self) -> str:
        return "sift-fetch"

    @property
    def display_name(self) -> str:
        return "sift-fetch"

    def is_available(self) -> bool:
        # No network or setup here: this runs on every `hermes tools` paint.
        return bool(self._service_url()) or sidecar.supported()

    def supports_search(self) -> bool:
        return False

    def supports_extract(self) -> bool:
        return True

    def _service_url(self) -> str:
        return str(self._ctx.get_config("service_url", "") or "").strip().rstrip("/")

    async def _endpoint(self) -> tuple[str, str, bool]:
        """(base URL, bearer token, managed?). Raises sidecar.NotReady."""
        if remote := self._service_url():
            from agent.secret_scope import get_secret
            return remote, (get_secret("SIFT_FETCH_API_KEY") or "").strip(), False
        if not sidecar.supported():
            raise sidecar.NotReady("the managed sift-fetch server is not supported on this OS yet; "
                                   "set the service_url setting to use an existing server")
        base, token = await sidecar.ensure_server(sidecar.Settings.from_ctx(self._ctx), START_WAIT)
        return base, token, True

    async def extract(self, urls: list[str], **kwargs: Any) -> list[dict[str, Any]]:
        """Per-URL failures come back as items with "error". kwargs (format, ...) are ignored: the
        server always returns Markdown, and Hermes truncates on its side."""
        import httpx

        t0 = time.monotonic()
        try:
            base, token, managed = await self._endpoint()
        except sidecar.NotReady as exc:
            return _failed(urls, str(exc))
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            timeout = max(10.0, CALL_BUDGET - (time.monotonic() - t0))
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(f"{base}/crawl", json={"urls": urls}, headers=headers)
                if resp.status_code == 401 and managed:  # a server from another setup holds the port
                    sidecar.stop()
                resp.raise_for_status()
                docs = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("sift-fetch at %s failed: %s", base, exc)
            return _failed(urls, f"sift-fetch: {exc}")
        # The server drops non-http(s) URLs and caps the count, so match results by source URL.
        by_source = {d.get("metadata", {}).get("source"): d for d in docs if isinstance(d, dict)}
        out = []
        for url in urls:
            doc = by_source.get(url)
            if doc is None:
                out.append(_failed([url], "not fetched (unsupported URL or over the per-call limit)")[0])
                continue
            meta = doc.get("metadata") or {}
            content = doc.get("page_content") or ""
            item = {"url": meta.get("final_url") or url, "title": meta.get("title", ""),
                    "content": content, "raw_content": content, "metadata": meta}
            if not content:
                item["error"] = meta.get("error") or "no content"
            out.append(item)
        return out

    def get_setup_schema(self) -> dict[str, Any]:
        return {
            "name": "sift-fetch", "badge": "free · local",
            "tag": "Page extraction on this machine: HTTP + headless Chromium, model-based main content, "
                   "PDFs via pdf-inspector and MinerU (formulas/tables). Sets itself up on first use, "
                   "or run `hermes sift-fetch setup`.",
            "env_vars": [],
        }
