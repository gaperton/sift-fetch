"""Compare pdf-inspector's modes on one PDF.

    uv run python bench/pdf_modes.py paper.pdf

Modes: classify/detect (metadata only), extract_text, per-page Markdown, full process, and
selective OCR (``--ocr``; needs PDFium + ONNX Runtime, see pdf-inspector's ocr-runtime guide).
MinerU is not part of this comparison; it is the second stage in ``sift_fetch.pdf``.

Metrics are structural, not a reference score: characters, headings, pipe-table rows, LaTeX
markers and timing. Use the same PDF for all modes.
"""
import argparse
import re
import time
from collections.abc import Callable
from pathlib import Path

import pdf_inspector

from sift_fetch.pdf.extract import strip_base64_images


def markdown_of(mode, result):
    if mode in ("classify", "detect"):
        return ""
    if mode == "text":
        return result
    if mode == "pages_md":
        return "\n\n".join(page.markdown for page in result.pages)
    return getattr(result, "markdown", None) or ""


def stats(md):
    md = strip_base64_images(md or "")
    return {
        "chars": len(md),
        "headings": sum(1 for line in md.splitlines() if line.startswith("#")),
        "table_rows": sum(1 for line in md.splitlines() if line.lstrip().startswith("|")),
        "html_tables": len(re.findall(r"<table\b", md, re.I)),
        "latex": md.count("$"),
        "base64": md.count("data:image/"),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("pdf")
    ap.add_argument("--ocr", action="store_true", help="also run selective OCR")
    args = ap.parse_args()
    data = Path(args.pdf).read_bytes()

    modes: list[tuple[str, Callable[[], object]]] = [
        ("classify", lambda: pdf_inspector.classify_pdf_bytes(data)),
        ("detect", lambda: pdf_inspector.detect_pdf_bytes(data)),
        ("text", lambda: pdf_inspector.extract_text_bytes(data)),
        ("pages_md", lambda: pdf_inspector.extract_pages_markdown_bytes(data)),
        ("process", lambda: pdf_inspector.process_pdf_bytes(data)),
    ]
    if args.ocr:
        modes.append(("ocr", lambda: pdf_inspector.process_pdf_with_ocr_bytes(data, mode="auto")))

    print(f"{'mode':10} {'s':>7} {'chars':>8} {'heads':>6} {'rows':>5} {'html':>5} {'latex':>6} {'b64':>4}")
    for name, fn in modes:
        started = time.monotonic()
        try:
            result = fn()
        except Exception as exc:
            print(f"{name:10} {time.monotonic() - started:7.2f}  ERROR {type(exc).__name__}: {exc}")
            continue
        md = markdown_of(name, result)
        s = stats(md)
        print(f"{name:10} {time.monotonic() - started:7.2f} {s['chars']:8} {s['headings']:6} "
              f"{s['table_rows']:5} {s['html_tables']:5} {s['latex']:6} {s['base64']:4}")


if __name__ == "__main__":
    main()
