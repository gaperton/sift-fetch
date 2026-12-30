"""Lifecycle owner for the HTML extraction models and the extraction cascade."""
import re
from typing import Literal

from ..config import FALLBACK, MIN_CHARS, log
from ..extractor import Extractor
from .extract import (FALLBACK_MIN_GAIN, found_nothing, html_text, page_meta, run_model)
from .models import HtmlSift, Pulpie, _has


class HtmlRuntime(Extractor[str]):
    def __init__(self) -> None:
        self.htmlsift = HtmlSift()
        self.pulpie = Pulpie()

    def load(self) -> None:
        """Load the HTML extraction models (blocking: call it in a thread). Pulpie is optional: a
        failure there only disables the fallback."""
        self.htmlsift.load()
        if self.pulpie.available():
            try:
                self.pulpie.load()
            except Exception as e:
                log.warning("pulpie unavailable (%r): no fallback when htmlsift finds nothing", e)
                self.pulpie.ex = None
        else:
            log.info("pulpie fallback off (FALLBACK=%r, pulpie %sinstalled)", FALLBACK,
                     "" if _has("pulpie") else "not ")

    def close(self) -> None:
        """Release the loaded HTML extraction models."""
        self.htmlsift.ex = None
        self.htmlsift.mode = None
        self.pulpie.ex = None

    def info(self) -> dict[str, object]:
        return {"htmlsift": self.htmlsift.mode, "pulpie": self.pulpie.ex is not None}

    def select_main_html(
        self,
        html: str,
        url: str = "",
        fallback_text: str | None = None,
    ) -> str:
        """Return the main-content HTML selected by the extraction pipeline."""
        if not (html or "").strip():
            return ""
        full = (fallback_text if fallback_text is not None else html_text(html)).strip()
        md, res = run_model(self.htmlsift, html, url)
        selected = res["html"] if res else ""
        if self.pulpie.ex is not None and found_nothing(res, md, full):
            md2, res2 = run_model(self.pulpie, html, url)
            if md2 is not None and len(md2) > FALLBACK_MIN_GAIN * len(md or ""):
                selected = res2["html"] if res2 else ""
        return selected

    def extract(
        self,
        html: str,
        url: str,
        fallback_text: str | None = None,
    ) -> tuple[str, Literal["htmlsift", "pulpie", "innertext"], dict[str, str]]:
        """Returns (markdown, method, meta). fallback_text = the page's visible text (computed with
        html_text when omitted). Blocking (model call / parsing): call it via asyncio.to_thread
        from async code."""
        full = (fallback_text if fallback_text is not None else html_text(html)).strip()
        md, method = None, "htmlsift"
        if html:
            md, res = run_model(self.htmlsift, html, url)
            if self.pulpie.ex is not None and found_nothing(res, md, full):
                md2, _ = run_model(self.pulpie, html, url)
                if md2 is not None and len(md2) > FALLBACK_MIN_GAIN * len(md or ""):
                    md, method = md2, "pulpie"
        if md is None or (len(md) < MIN_CHARS and len(full) > len(md)):  # the models kept (almost) nothing
            md, method = full, "innertext"
        meta = page_meta(html) if html else {}
        if meta.get("title") and not re.search(r"^# ", md[:1000], re.M):
            md = f"# {meta['title']}\n\n{md}"
        return md.strip(), method, meta
