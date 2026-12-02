"""PDF -> Markdown in two stages.

pdf-inspector is the fast first stage: it reads the PDF text layer, keeps the reading order and
turns tables into Markdown, but it has no formula model and never outputs LaTeX. MinerU is the main
stage for formulas and for tables the first stage renders badly; it is installed by the ``pdf``
extra (``uv sync --extra pdf``). ``PDF_ENGINE=auto`` keeps plain tables on pdf-inspector and runs
MinerU only for math-looking text or damaged tables, and never for documents longer than
``PDF_MINERU_MAX_PAGES`` (large reports stay on the fast stage); ``mineru`` always runs it;
``inspector`` never does. Without MinerU the first stage's result is served as is.

MinerU embeds page images as ``data:image/...;base64,...`` URIs; they are always stripped. A single
figure can add a megabyte to a response, and the service returns text for LLMs, not a page preview.
"""
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from .config import (PDF_ENGINE, PDF_INSPECTOR_OCR, PDF_MAX_PAGES, PDF_MINERU_MAX_PAGES,
                     PDF_MINERU_OCR_MODE, PDF_MINERU_TIER, PDF_MINERU_TIMEOUT, PDF_MINERU_VLM, log)

_MINERU_LOCK = threading.Lock()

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
    """Why the fast stage should escalate: scan, formulas, or a table Markdown cannot express."""
    # is_complex_layout is deliberately not a trigger: pdf-inspector sets it on every table page,
    # including ones it renders correctly. Formulas and damaged tables are the useful signals.
    if meta.get("needs_ocr"):
        return "ocr"
    if _looks_mathy(md):
        return "math"
    if _tables_need_mineru(md):
        return "table"
    return None


def _needs_mineru(md, meta):
    return _mineru_reason(md, meta) is not None


def _pages():
    return list(range(1, PDF_MAX_PAGES + 1)) if PDF_MAX_PAGES else None


def _inspector_extract(data, ocr=False):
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


def _pypdf_extract(data):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    text = "\n\n".join((page.extract_text() or "").strip() for page in reader.pages)
    meta = {}
    info = reader.metadata
    if info and info.title:
        meta["title"] = str(info.title)
    if info and info.author:
        meta["author"] = str(info.author)
    meta.update({"pdf_engine": "pypdf", "page_count": len(reader.pages),
                 "needs_ocr": not text.strip()})
    return strip_base64_images(text), meta


def _mineru_extract(data):
    """Run MinerU locally (no remote service) and return its Markdown, without base64 images."""
    if not HAS_MINERU:
        raise RuntimeError("MinerU is not installed; install the `pdf` extra")
    with tempfile.TemporaryDirectory(prefix="sift-pdf-") as tmp:
        pdf_path = os.path.join(tmp, "input.pdf")
        out_path = os.path.join(tmp, "output.md")
        config_path = os.path.join(tmp, "mineru.yaml")
        Path(pdf_path).write_bytes(data)
        # A per-run config keeps the app's ~/.mineru config untouched and pins the VLM engine
        # (MLX on Apple Silicon, auto elsewhere).
        Path(config_path).write_text(
            json.dumps({"model": {"vlm": {"engine": PDF_MINERU_VLM}}}), encoding="utf-8")
        cmd = [sys.executable, "-m", "mineru.kit.main", "parse", pdf_path, "-o", out_path,
               "--tier", PDF_MINERU_TIER, "--ocr-mode", PDF_MINERU_OCR_MODE,
               "--disable-image-analysis", "--pages",
               f"1-{PDF_MAX_PAGES}" if PDF_MAX_PAGES else "all"]
        env = {**os.environ, "MINERU_CONFIG": config_path}
        started = time.monotonic()
        with _MINERU_LOCK:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=PDF_MINERU_TIMEOUT, env=env)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[-800:]
            raise RuntimeError(f"mineru exited with {proc.returncode}: {detail}")
        md = Path(out_path).read_text(encoding="utf-8", errors="replace") if os.path.exists(out_path) else proc.stdout
        return strip_base64_images(md), {
            "pdf_engine": "mineru",
            "mineru_tier": PDF_MINERU_TIER,
            "mineru_vlm": PDF_MINERU_VLM,
            "mineru_ocr_mode": PDF_MINERU_OCR_MODE,
            "mineru_seconds": round(time.monotonic() - started, 1),
        }


def extract_pdf(data, url=""):
    """PDF bytes -> (markdown, method, metadata). pdf-inspector first, MinerU when needed."""
    engine = PDF_ENGINE if PDF_ENGINE in ("auto", "mineru", "inspector") else "auto"
    method, meta = "pypdf", {}
    try:
        if HAS_INSPECTOR:
            try:
                md, meta = _inspector_extract(data, ocr=PDF_INSPECTOR_OCR)
                method = "pdf-inspector-ocr" if PDF_INSPECTOR_OCR else "pdf-inspector"
            except Exception as e:
                if PDF_INSPECTOR_OCR:
                    log.warning("pdf-inspector OCR failed on %s (%r); using native extraction", url, e)
                    md, meta = _inspector_extract(data, ocr=False)
                    method = "pdf-inspector"
                else:
                    raise
        else:
            md, meta = _pypdf_extract(data)
    except Exception as e:
        log.warning("pdf-inspector failed on %s (%r); using pypdf", url, e)
        md, meta = _pypdf_extract(data)
        method = "pypdf"

    reason = "forced" if engine == "mineru" else _mineru_reason(md, meta)
    page_count = meta.get("page_count") or 0
    if engine == "auto" and PDF_MINERU_MAX_PAGES and page_count > PDF_MINERU_MAX_PAGES:
        # Large reports stay on the fast stage even when they contain formulas/tables. An explicit
        # PDF_ENGINE=mineru is an operator override and skips this check.
        meta["mineru_skipped"] = "too_large"
        log.info("PDF has %d pages (> PDF_MINERU_MAX_PAGES=%d); keeping pdf-inspector",
                 page_count, PDF_MINERU_MAX_PAGES)
    elif engine == "mineru" or (engine == "auto" and HAS_MINERU and reason):
        try:
            mineru_md, mineru_meta = _mineru_extract(data)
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
                if PDF_MAX_PAGES and (merged.get("page_count") or 0) > PDF_MAX_PAGES:
                    merged["truncated_pages"] = True
                return mineru_md, "mineru", {k: v for k, v in merged.items() if v is not None}
            log.warning("mineru returned no text for %s; keeping %s", url, method)
        except Exception as e:
            log.warning("mineru failed on %s (%r); keeping %s", url, e, method)

    if PDF_MAX_PAGES and (meta.get("page_count") or 0) > PDF_MAX_PAGES:
        meta["truncated_pages"] = True
    return md, method, meta
