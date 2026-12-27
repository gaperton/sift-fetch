"""Lifecycle owner for PDF extraction: owns the MinerU worker process and runs the PDF cascade."""
from typing import Any, Literal, cast

from ..config import PDF_MINERU_IDLE, log
from . import extract as pdf_extract
from .extract import WATCHDOG_START
from .mineru_worker import Worker


class PdfRuntime:
    def __init__(self, worker: object | None = None) -> None:
        self.worker: Worker = cast(Worker, worker) if worker is not None else Worker(
            idle=PDF_MINERU_IDLE, start_grace=WATCHDOG_START)

    def close(self) -> None:
        """Stop the MinerU worker (service shutdown); the next PDF that needs it starts a new one."""
        self.worker.stop()

    def inspect(self, data: bytes, ocr: bool = False) -> tuple[str, dict[str, object]]:
        return pdf_extract._inspector_extract(data, ocr=ocr)

    def text_layer(self, data: bytes) -> str:
        return pdf_extract._text_layer(data)

    def mineru(
        self,
        data: bytes,
        ocr_mode: str | None = None,
        pages: int | None = None,
    ) -> tuple[str, dict[str, object]]:
        return pdf_extract._mineru_extract(data, ocr_mode=ocr_mode, pages=pages, worker=self.worker)

    def extract_pdf(
        self,
        data: bytes,
        url: str = "",
    ) -> tuple[str, Literal["pdf-inspector", "pdf-inspector-ocr", "pdf-inspector-text", "mineru"], dict[str, object]]:
        """PDF bytes -> (markdown, method, metadata). pdf-inspector first; MinerU when the first stage
        sees a scan, lost text, formulas or a damaged table (PDF_ENGINE=auto). When MinerU is missing,
        fails or the document is longer than PDF_MINERU_MAX_PAGES, the first stage's Markdown is served, or
        the plain text layer when the Markdown lost most of the text."""
        engine = (pdf_extract.PDF_ENGINE
                  if pdf_extract.PDF_ENGINE in ("auto", "mineru", "inspector") else "auto")
        if not pdf_extract.HAS_INSPECTOR:
            raise RuntimeError("pdf-inspector is not installed")
        method: Literal["pdf-inspector", "pdf-inspector-ocr", "pdf-inspector-text", "mineru"] = (
            "pdf-inspector-ocr" if pdf_extract.PDF_INSPECTOR_OCR else "pdf-inspector")
        meta: dict[str, Any]
        try:
            try:
                md, meta = self.inspect(data, ocr=pdf_extract.PDF_INSPECTOR_OCR)
            except Exception as e:
                if not pdf_extract.PDF_INSPECTOR_OCR:
                    raise
                log.warning("pdf-inspector OCR failed on %s (%r); using native extraction", url, e)
                md, meta = self.inspect(data, ocr=False)
                method = "pdf-inspector"
        except Exception as e:
            log.warning("pdf-inspector Markdown failed on %s (%r); using the text layer", url, e)
            md, meta = "", cast(dict[str, Any], {"pdf_engine": "pdf-inspector"})
        text = self.text_layer(data)
        if pdf_extract._text_lost(md, text):
            meta["text_lost"] = True
        if not md.strip() and not text:
            meta["needs_ocr"] = True  # no Markdown and no text layer: a scan (also when the first stage failed)

        reason = ("forced" if engine == "mineru"
                  else pdf_extract._mineru_reason(md, meta))
        pages = cast(int, meta.get("page_count") or 0)
        if pdf_extract.PDF_MAX_PAGES:
            pages = min(pages, pdf_extract.PDF_MAX_PAGES)  # MinerU parses only those
        if (engine == "auto" and pdf_extract.HAS_MINERU and reason and pdf_extract.PDF_MINERU_MAX_PAGES
                and pages > pdf_extract.PDF_MINERU_MAX_PAGES):
            # Long documents stay on the fast stage: MinerU takes ~1 s a page and has no time limit.
            # PDF_ENGINE=mineru is an operator override.
            meta["mineru_skipped"] = "too_large"
            log.info("PDF has %d pages (> PDF_MINERU_MAX_PAGES=%d); keeping pdf-inspector",
                     pages, pdf_extract.PDF_MINERU_MAX_PAGES)
        elif engine == "mineru" or (engine == "auto" and pdf_extract.HAS_MINERU and reason):
            # A scan has no text layer: MinerU's default "txt" mode would read nothing (30 chars of a
            # handwritten 1914 letter, against 696 with OCR).
            ocr_mode = ("auto" if reason == "ocr" and pdf_extract.PDF_MINERU_OCR_MODE == "txt"
                        else pdf_extract.PDF_MINERU_OCR_MODE)
            try:
                mineru_md, mineru_meta = self.mineru(data, ocr_mode=ocr_mode, pages=pages or None)
                if mineru_md.strip():
                    merged = {**meta, **mineru_meta}
                    merged["pdf_first_stage"] = method
                    merged["page_count"] = merged.get("page_count") or meta.get("page_count")
                    merged["pages_with_tables"] = meta.get("pages_with_tables", [])
                    merged["pages_with_columns"] = meta.get("pages_with_columns", [])
                    merged["title"] = meta.get("title") or mineru_meta.get("title")
                    merged["author"] = meta.get("author") or mineru_meta.get("author")
                    merged["formulas"] = mineru_md.count("$")
                    merged["mineru_reason"] = reason
                    if meta.get("needs_ocr"):
                        merged["first_stage_needs_ocr"] = True
                    merged["needs_ocr"] = False
                    if pdf_extract.PDF_MAX_PAGES and cast(int, merged.get("page_count") or 0) > pdf_extract.PDF_MAX_PAGES:
                        merged["truncated_pages"] = True
                    return mineru_md, "mineru", {k: v for k, v in merged.items() if v is not None}
                log.warning("mineru returned no text for %s; keeping %s", url, method)
                meta["mineru_failed"] = "empty"
            except Exception as e:
                log.warning("mineru failed on %s (%r); keeping %s", url, e, method)
                meta["mineru_failed"] = type(e).__name__

        if meta.get("text_lost"):
            md, method = text, "pdf-inspector-text"
        if pdf_extract.PDF_MAX_PAGES and cast(int, meta.get("page_count") or 0) > pdf_extract.PDF_MAX_PAGES:
            meta["truncated_pages"] = True
        return md, method, meta
