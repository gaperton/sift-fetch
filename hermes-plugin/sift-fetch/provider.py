"""web_extract through a sift-fetch service (its Open WebUI-compatible /crawl endpoint).

Extract-only: pair it with any search backend, e.g.

    web:
      search_backend: searxng
      extract_backend: sift-fetch

Env: SIFT_FETCH_URL=http://127.0.0.1:11237 (required), SIFT_FETCH_API_KEY (only if the service
has API_KEY set), SIFT_FETCH_TIMEOUT (seconds per call, default 120).
"""
from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from agent.web_search_provider import WebSearchProvider

logger = logging.getLogger(__name__)


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


class SiftFetchProvider(WebSearchProvider):
    @property
    def name(self) -> str:
        return "sift-fetch"

    @property
    def display_name(self) -> str:
        return "sift-fetch"

    def is_available(self) -> bool:
        # No network here: this runs on every `hermes tools` paint.
        return bool(_env("SIFT_FETCH_URL"))

    def supports_search(self) -> bool:
        return False

    def supports_extract(self) -> bool:
        return True

    async def extract(self, urls: list[str], **kwargs: Any) -> list[dict[str, Any]]:
        """One /crawl call for all URLs (the service fetches them in parallel). Per-URL failures come
        back as items with "error". kwargs (format, include_raw, max_chars) are ignored: the service
        always returns Markdown, and Hermes truncates on its side."""
        base = _env("SIFT_FETCH_URL").rstrip("/")
        if not base:
            return [{"url": u, "title": "", "error": "SIFT_FETCH_URL is not set"} for u in urls]
        headers = {"Accept": "application/json"}
        if key := _env("SIFT_FETCH_API_KEY"):
            headers["Authorization"] = f"Bearer {key}"
        timeout = float(_env("SIFT_FETCH_TIMEOUT", "120"))
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(f"{base}/crawl", json={"urls": urls}, headers=headers)
                resp.raise_for_status()
                docs = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("sift-fetch at %s failed: %s", base, exc)
            return [{"url": u, "title": "", "error": f"sift-fetch at {base}: {exc}"} for u in urls]
        # The service drops non-http(s) URLs and caps the count, so match results by source URL.
        by_source = {d.get("metadata", {}).get("source"): d for d in docs if isinstance(d, dict)}
        out = []
        for url in urls:
            doc = by_source.get(url)
            if doc is None:
                out.append({"url": url, "title": "", "error": "not fetched (unsupported URL or over the per-call limit)"})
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
            "name": "sift-fetch", "badge": "free · self-hosted",
            "tag": "Page extraction via your sift-fetch service (HTTP + headless Chromium, model-based main content).",
            "env_vars": [{"key": "SIFT_FETCH_URL", "prompt": "sift-fetch service URL (e.g. http://127.0.0.1:11237)"}],
        }
