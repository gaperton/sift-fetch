"""Put back what the main-content model cut out of a data table it otherwise kept.

htmlsift classifies render lines, and a table row is a line: pruning keeps the selected rows and
drops the rest one by one, and cuts cells out of the rows it keeps. A page's main table then comes
out with holes (Hacker News: the rank and vote cells of every story, the points/comments row of
most), and a row that lost a cell shifts its other cells into the wrong columns. What the model kept
of a data table says the table is content, so its cells and rows come back from the unpruned page:

- data tables only: not layout tables (extract's is_layout_table on the unpruned table) and not
  tables holding other tables. A site laid out as "menu | article | ads" in one table row would get
  its menu and ads back (measured: money.cnn.com, china.org.cn pages of WebMainBench);
- cells: every row the model kept gets its missing cells back (column alignment);
- rows: when the model kept at least MIN_ROWS rows and MIN_SHARE of all.

Lists are not restored: on WebMainBench and WCXB, putting back the items of lists the model kept a
few of (comment threads, mega-menus, related products) cost precision and found no content the
references count.

Usage around the prune: original = snapshot(root); prune(root, ...); restore(root, original).
"""
import copy

from .tables import is_layout_table, table_rows

ATTR = "data-sift-id"
TAGGED = ("table", "thead", "tbody", "tfoot", "tr", "td", "th")
SECTIONS = ("thead", "tbody", "tfoot")
MIN_ROWS, MIN_SHARE = 2, 0.3


def snapshot(root):
    """Tag root's table elements with ids and return an unpruned copy of it."""
    for i, el in enumerate(root.iter(*TAGGED)):
        el.set(ATTR, str(i))
    return copy.deepcopy(root)


def _merge(dst, src, tags, kept):
    """Insert into dst, at their original positions, the children of src with a tag in tags that
    dst lacks (kept: id -> element of the pruned tree)."""
    pos = -1
    for child in src:
        if not isinstance(child.tag, str) or child.tag not in tags:
            continue
        twin = kept.get(child.get(ATTR))
        if twin is not None and twin.getparent() is dst:
            pos = dst.index(twin)
        else:
            pos += 1
            dst.insert(pos, copy.deepcopy(child))


def restore(root, original):
    """Bring back missing cells and rows of data tables (see the module doc); then drop the ids."""
    kept = {el.get(ATTR): el for el in root.iter(*TAGGED) if el.get(ATTR) is not None}
    orig = {el.get(ATTR): el for el in original.iter(*TAGGED) if el.get(ATTR) is not None}
    data_rows = []  # ids of the rows of data tables the model kept something of
    for tid, table in list(kept.items()):
        o = orig.get(tid)
        if table.tag != "table" or o is None or o.xpath(".//table") or is_layout_table(o):
            continue
        rows = table_rows(o)
        data_rows += [r.get(ATTR) for r in rows]
        n = sum(1 for r in rows if r.get(ATTR) in kept)
        if n >= MIN_ROWS and n >= MIN_SHARE * len(rows):
            for src in [o, *(s for s in o if s.tag in SECTIONS)]:
                dst = kept.get(src.get(ATTR))
                if dst is not None:
                    _merge(dst, src, ("tr",), kept)
    kept = {el.get(ATTR): el for el in root.iter(*TAGGED) if el.get(ATTR) is not None}
    for rid in data_rows:
        tr = kept.get(rid)
        if tr is not None:
            _merge(tr, orig[rid], ("td", "th"), kept)
    for el in root.iter():
        if isinstance(el.tag, str):
            el.attrib.pop(ATTR, None)
