from typing import Literal

def initialize() -> None:
    """Load the HTML extraction models."""

def close() -> None:
    """Release the loaded HTML extraction models."""

def extract(
    html: str,
    url: str,
    fallback_text: str | None = ...,
) -> tuple[str, Literal["htmlsift", "pulpie", "innertext"], dict[str, str]]:
    """Returns (markdown, method, meta). fallback_text = the page's visible text (computed with
    html_text when omitted). Blocking (model call / parsing): call it via asyncio.to_thread
    from async code."""

__all__ = ("initialize", "close", "extract")
