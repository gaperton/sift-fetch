"""Table helpers shared by extract.py (Markdown conversion) and restore.py (pruning repair)."""


# Not <p>/<ul>: Word/Confluence/CMS data tables wrap every cell's text in <p> (WebMainBench lost
# 52 table rows on one page to that rule).
CELL_BLOCKS = ".//h1|.//h2|.//h3|.//h4|.//h5|.//h6"


def table_rows(t):
    return t.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr")


def is_layout_table(t):
    """Layout (not data) table, Readability-style: role=presentation, a short (<= 5 rows) wrapper of
    another table, one column, headings inside cells, a single row with an empty (image-only) cell, or
    a short table (<= 3 rows) with a prose-sized cell (paulgraham.com: the whole essay in one cell of a
    one-row table). A table with th/thead/caption is data; data tables with long descriptions have
    many rows."""
    if (t.get("role") or "").lower() in ("presentation", "none"):
        return True
    rows = table_rows(t)
    if t.xpath(".//table") and len(rows) <= 5:
        return True  # page skeleton (header/nav/content/footer); a long table with a nested one is data
    if t.xpath(".//th|./thead|./caption"):
        return False
    cells = [c for r in rows for c in r if c.tag in ("td", "th")]
    if not cells or max(sum(1 for c in r if c.tag in ("td", "th")) for r in rows) <= 1:
        return True
    if any(c.xpath(CELL_BLOCKS) for c in cells):
        return True
    if len(rows) == 1 and any(not c.text_content().strip() for c in cells):
        return True  # a thumbnail cell next to its text, one table per card (wvinbath.com: 50 of them)
    return len(rows) <= 3 and any(len(" ".join(c.text_content().split())) > 400 for c in cells)
