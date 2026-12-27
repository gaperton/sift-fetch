"""Scoring shared by bench/eval.py and sift_fetch.html.tables_bench. Standard library + lxml (already a dependency).

Text: Markdown is reduced to plain lowercase text (links to their text, emphasis/heading/table marks
removed) and compared as bags of words: precision, recall, F1 against a reference.

Tables: reference and output tables are parsed into rows of normalized cell texts (GFM pipe tables,
html2text-style pipe tables, and <table> elements, e.g. WebMainBench's references for merged cells).
Each reference table is scored against the output table that matches it best:
    content  share of its non-empty cells whose text appears anywhere in the output
    cellF1   F1 of its cell multiset against the best-matching output table (structure kept)
    rows     share of its rows found verbatim (same non-empty cells, same order) in that table
"""
import html as htmllib
import re
from collections import Counter

import lxml.html
from lxml import etree

WORD = re.compile(r"\w+", re.U)
MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
TAG = re.compile(r"<[^>]+>")
SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


# ---------------------------------------------------------------- text
def plain(md):
    """Markdown -> plain lowercase text with single spaces."""
    md = MD_LINK.sub(r"\1", md or "")
    md = re.sub(r"[*_#>|`]+", " ", md)
    return " ".join(md.split()).lower()


def prf(output, reference):
    """(precision, recall, F1) of output's words against reference's, as bags of words."""
    a, b = Counter(WORD.findall(plain(output))), Counter(WORD.findall(plain(reference)))
    inter = sum((a & b).values())
    if not inter:
        return 0.0, 0.0, 0.0
    p, r = inter / sum(a.values()), inter / sum(b.values())
    return p, r, 2 * p * r / (p + r)


def snippet_share(output_plain, snippets):
    """Share of snippets (whitespace/case-normalized) found in output_plain; None when there are none."""
    snippets = [" ".join(s.split()).lower() for s in snippets if s and s.strip()]
    return sum(1 for s in snippets if s in output_plain) / len(snippets) if snippets else None


# ---------------------------------------------------------------- tables
def norm_cell(s):
    s = MD_LINK.sub(r"\1", s or "")
    s = TAG.sub(" ", s)
    s = htmllib.unescape(s).replace("\\|", "|")
    s = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|<>~])", r"\1", s)
    s = re.sub(r"(\*\*|__|`|~~)", "", s)
    s = re.sub(r"(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)", "", s)
    return re.sub(r"\s+", " ", s).strip().lower().strip(" :;,.")


def _split_row(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return re.split(r"(?<!\\)\|", line)


def gfm_tables(md):
    """Pipe tables (GFM, or html2text's without outer pipes) -> tables as lists of rows of cells."""
    lines, out, i = (md or "").splitlines(), [], 0
    while i < len(lines):
        if i + 1 < len(lines) and "|" in lines[i] and "-" in lines[i + 1] and SEP.match(lines[i + 1]):
            rows, j = [_split_row(lines[i])], i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                rows.append(_split_row(lines[j]))
                j += 1
            out.append([[norm_cell(c) for c in r] for r in rows])
            i = j
        else:
            i += 1
    return out


def html_tables(fragment):
    """<table> elements in an HTML fragment (each table's own rows only) -> tables of cells."""
    if "<table" not in (fragment or "").lower():
        return []
    try:
        doc = lxml.html.fromstring(f"<div>{fragment}</div>")
    except (ValueError, etree.ParserError):
        return []
    out = []
    for t in doc.iter("table"):
        rows = [[norm_cell(c.text_content()) for c in tr if c.tag in ("td", "th")]
                for tr in t.iter("tr") if next(tr.iterancestors("table"), None) is t]
        if rows:
            out.append(rows)
    return out


def md_tables(md):
    return gfm_tables(md) + html_tables(md)


def cells(table):
    return [c for r in table for c in r if c]


def _row_keys(table):
    return [tuple(c for c in r if c) for r in table if any(r)]


def table_score(ref, out_text, out_tables):
    """{"content", "cellF1", "rows"} of a reference table against an output (see the module doc);
    None for a reference with fewer than 2 non-empty cells."""
    ref_cells = cells(ref)
    if len(ref_cells) < 2:
        return None
    content = sum(1 for c in ref_cells if c in out_text) / len(ref_cells)
    ref_c, ref_rows = Counter(ref_cells), _row_keys(ref)
    best_f1 = best_rows = 0.0
    for t in out_tables:
        tc = Counter(cells(t))
        inter = sum((ref_c & tc).values())
        if not inter:
            continue
        p, r = inter / sum(tc.values()), inter / sum(ref_c.values())
        f1 = 2 * p * r / (p + r)
        if f1 > best_f1:
            out_rows = set(_row_keys(t))
            best_f1, best_rows = f1, sum(1 for k in ref_rows if k in out_rows) / max(1, len(ref_rows))
    return {"content": content, "cellF1": best_f1, "rows": best_rows}


def reference_tables(md):
    """The tables of a reference Markdown worth scoring (>= 2 non-empty cells)."""
    return [t for t in md_tables(md) if len(cells(t)) >= 2]


def output_text(md):
    """The normalized text of an output, for table_score's content check."""
    return norm_cell(md)
