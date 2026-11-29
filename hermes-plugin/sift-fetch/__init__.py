"""sift-fetch web_extract backend for Hermes Agent: a thin client of a sift-fetch service."""
from __future__ import annotations

from .provider import SiftFetchProvider


def register(ctx) -> None:
    ctx.register_web_search_provider(SiftFetchProvider())
