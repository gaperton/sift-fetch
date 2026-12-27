"""PDF -> Markdown in two stages.

pdf-inspector is the fast first stage: it reads the PDF text layer, keeps the reading order and
turns tables into Markdown, but it has no formula model and never outputs LaTeX, and its Markdown
can lose text its own plain text layer has (small print). MinerU is the main stage for scans,
formulas and tables the first stage renders badly; it is installed by the ``pdf`` extra
(``uv sync --extra pdf``). ``PDF_ENGINE=auto`` runs MinerU only for scans (with OCR), lost text,
math-looking text or damaged tables, and never for documents longer than ``PDF_MINERU_MAX_PAGES``
(50, ~1 s a page: MinerU has no time limit of its own); ``mineru`` always runs it; ``inspector``
never does. Without MinerU, or when it fails, the first stage's Markdown is served, or its plain
text layer when the Markdown lost most of the text.

Measured on olmOCR-bench (bench/pdf_eval.py): see bench/README.md.

MinerU embeds page images as ``data:image/...;base64,...`` URIs; they are always stripped. A single
figure can add a megabyte to a response, and the service returns text for LLMs, not a page preview.
"""
import importlib.util
import re
import time
from typing import Any

from ..config import (PDF_ENGINE, PDF_INSPECTOR_OCR, PDF_MAX_PAGES, PDF_MINERU_MAX_PAGES,
                      PDF_MINERU_OCR_MODE, PDF_MINERU_TIER, PDF_MINERU_VLM, PDF_MINERU_WATCHDOG)

WATCHDOG_BASE = 60.0    # s per parse, on top of PDF_MINERU_WATCHDOG a page
WATCHDOG_START = 300.0  # s more when the parse starts the worker (see config.PDF_MINERU_WATCHDOG)

_MD_DATA_IMAGE = re.compile(r"!\[[^\]]*\]\(\s*data:image/[^)]*\)", re.I | re.S)
_HTML_DATA_IMAGE = re.compile(r"<img\b[^>]*\bsrc\s*=\s*[\"']data:image/[^\"']*[\"'][^>]*>", re.I | re.S)
_DATA_IMAGE = re.compile(r"data:image/[^)\"'\s]+", re.I)
_MATH_SYMBOL = re.compile(r"[=^_∑∫√≈≤≥→±×÷]")
_MATH_WORD = re.compile(r"\b(?:sin|cos|tan|log|ln|exp|max|min|softmax|frac|sqrt|sum|prod|"
                        r"alpha|beta|gamma|delta|theta|lambda|sigma|mu|omega)\b", re.I)


def _has(module):
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


HAS_INSPECTOR = _has("pdf_inspector")
HAS_MINERU = _has("mineru")


def strip_base64_images(md):
    """Remove embedded images (data:image/...;base64,...) from Markdown/HTML output."""
    md = _MD_DATA_IMAGE.sub("", md or "")
    md = _HTML_DATA_IMAGE.sub("", md)
    md = _DATA_IMAGE.sub("", md)
    return re.sub(r"\n{3,}", "\n\n", md).strip()


def _looks_mathy(md):
    """True for text that likely came from formula-heavy pages (no TeX in the PDF text layer)."""
    sample = (md or "")[:30000]
    symbols = len(_MATH_SYMBOL.findall(sample))
    words = len(_MATH_WORD.findall(sample))
    return symbols >= 8 or (symbols >= 4 and words >= 2)


def _gfm_tables(md):
    """Rows of the Markdown pipe tables in md, outer pipes removed, empty cells kept."""
    lines = (md or "").splitlines()
    tables, i = [], 0
    while i + 1 < len(lines):
        if "|" in lines[i] and re.match(r"^\s*\|?\s*:?-{3,}", lines[i + 1]):
            rows, j = [], i
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                line = lines[j].strip()
                line = line[1:] if line.startswith("|") else line
                line = line[:-1] if line.endswith("|") else line
                rows.append([cell.strip() for cell in line.split("|")])
                j += 1
            tables.append(rows)
            i = j
        else:
            i += 1
    return tables


# Strong table-cell math only: "1×27W" in a product description is not a formula, "x^2" or
# "a = b" is.
_TABLE_MATH = re.compile(r"[=^_\\∑∫√≈≤≥]")
_MERGED_NUMBERS = re.compile(r"^\d+(?:\s+\d+)+$")


def _tables_need_mineru(md):
    """Tables pdf-inspector renders badly: math inside cells, ragged rows or rowspan-like gaps.

    A plain table is left to pdf-inspector: it keeps the cells and columns, and MinerU costs
    seconds per page. Empty leading cells in a data row mean a rowspan/merged cell the Markdown
    table cannot express; strong math operators in cells mean the converter split an expression
    across columns.
    """
    for table in _gfm_tables(md):
        if len(table) < 2:
            continue
        width = len(table[0])
        if any(len(row) != width for row in table):
            return True
        if any(_TABLE_MATH.search(cell) for row in table for cell in row):
            return True
        if any(not row[0].strip() for row in table[1:]):
            return True
        # "4 5 6" in a year column: three rowspanned rows collapsed into one cell.
        if any(_MERGED_NUMBERS.match(row[0]) for row in table[1:]):
            return True
    return False


def _mineru_reason(md, meta):
    """Why the fast stage should escalate: scan, lost text, formulas, or a table Markdown cannot
    express."""
    # is_complex_layout is deliberately not a trigger: pdf-inspector sets it on every table page,
    # including ones it renders correctly. Formulas and damaged tables are the useful signals.
    if meta.get("needs_ocr"):
        return "ocr"
    if meta.get("text_lost"):
        return "text_lost"
    if _looks_mathy(md):
        return "math"
    if _tables_need_mineru(md):
        return "table"
    return None


def _needs_mineru(md, meta):
    return _mineru_reason(md, meta) is not None


def _pages():
    return list(range(1, PDF_MAX_PAGES + 1)) if PDF_MAX_PAGES else None


def _inspector_extract(data, ocr=False) -> tuple[str, dict[str, Any]]:
    import pdf_inspector

    pages = _pages()
    if ocr:
        result = pdf_inspector.process_pdf_with_ocr_bytes(data, mode="auto", page_numbers=pages)
    else:
        result = pdf_inspector.process_pdf_bytes(data, pages=pages)
    md = strip_base64_images(result.markdown or "")
    meta = {
        "pdf_engine": "pdf-inspector",
        "pdf_type": getattr(result, "pdf_type", None),
        "page_count": getattr(result, "page_count", None),
        "pages_with_tables": getattr(result, "pages_with_tables", []) or [],
        "pages_with_columns": getattr(result, "pages_with_columns", []) or [],
        "needs_ocr": bool(getattr(result, "pages_needing_ocr", [])
                          or getattr(result, "pages_recommending_hosted", [])),
        "has_encoding_issues": bool(getattr(result, "has_encoding_issues", False)),
        "confidence": getattr(result, "confidence", None),
        "is_complex_layout": bool(getattr(result, "is_complex_layout", False)
                                  or getattr(result, "is_complex", False)),
        "title": getattr(result, "title", None),
        "author": getattr(result, "author", None),
    }
    if ocr:
        meta["pages_routed_to_ocr"] = getattr(result, "pages_routed_to_ocr", []) or []
        if not meta["pdf_type"]:
            try:
                meta["pdf_type"] = pdf_inspector.classify_pdf_bytes(data).pdf_type
            except Exception:
                pass
    return md, {k: v for k, v in meta.items() if v not in (None, [], "")}


TEXT_LOST_SHARE = 0.3  # Markdown under this share of the text layer: the Markdown stage lost text
TEXT_LOST_MIN = 200    # chars of text layer below which a short Markdown is not a loss


def _text_layer(data):
    """The PDF's plain text layer (pdf-inspector's extract_text), "" when there is none or it fails.
    The check on the Markdown stage: on olmOCR-bench's small-print pages process_pdf returned
    nothing for 35 of 40 pages and two table pages lost ~95% of their text, while the text layer
    had all of it."""
    import pdf_inspector

    try:
        return (pdf_inspector.extract_text_bytes(data) or "").strip()
    except Exception:
        return ""


def _text_lost(md, text):
    return len(text) >= TEXT_LOST_MIN and len((md or "").strip()) < TEXT_LOST_SHARE * len(text)


def _mineru_extract(data, ocr_mode=None, pages=None, *, worker) -> tuple[str, dict[str, Any]]:
    """Run MinerU locally (no remote service) in its worker process and return its Markdown, without
    base64 images. One MinerU at a time (its models take GPU memory); a second PDF waits for the first."""
    ocr_mode = ocr_mode or PDF_MINERU_OCR_MODE
    if not HAS_MINERU:
        raise RuntimeError("MinerU is not installed; install the `pdf` extra")
    started = time.monotonic()
    # pages: what MinerU will parse. Unknown (the first stage could not read the PDF, the likeliest
    # place for a hang) counts as the auto page cap.
    pages = pages or PDF_MAX_PAGES or PDF_MINERU_MAX_PAGES or 50
    timeout = WATCHDOG_BASE + PDF_MINERU_WATCHDOG * pages if PDF_MINERU_WATCHDOG else None
    md, pages, warm = worker.parse(data, tier=PDF_MINERU_TIER, ocr_mode=ocr_mode, vlm=PDF_MINERU_VLM,
                                    page_range=f"1-{PDF_MAX_PAGES}" if PDF_MAX_PAGES else "",
                                    timeout=timeout)
    return strip_base64_images(md), {
        "pdf_engine": "mineru",
        "mineru_tier": PDF_MINERU_TIER,
        "mineru_vlm": PDF_MINERU_VLM,
        "mineru_ocr_mode": ocr_mode,
        "mineru_pages": pages,
        "mineru_warm": warm,
        "mineru_seconds": round(time.monotonic() - started, 1),
    }
