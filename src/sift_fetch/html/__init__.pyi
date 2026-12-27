from typing import Literal

class HtmlRuntime:
    def __init__(self) -> None: ...
    def load(self) -> None:
        """Load the HTML extraction models (blocking: call it in a thread)."""
    def close(self) -> None:
        """Release the loaded HTML extraction models."""
    def info(self) -> dict[str, object]: ...
    def select_main_html(
        self,
        html: str,
        url: str = ...,
        fallback_text: str | None = ...,
    ) -> str:
        """Return the main-content HTML selected by the extraction pipeline."""
    def extract(
        self,
        html: str,
        url: str,
        fallback_text: str | None = ...,
    ) -> tuple[str, Literal["htmlsift", "pulpie", "innertext"], dict[str, str]]:
        """Returns (markdown, method, meta). fallback_text = the page's visible text (computed with
        html_text when omitted). Blocking (model call / parsing): call it via asyncio.to_thread
        from async code."""

__all__ = ("HtmlRuntime",)
