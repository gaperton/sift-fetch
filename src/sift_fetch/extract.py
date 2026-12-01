"""HTML/PDF/text -> Markdown.

A model selects the page's main content (models.py: htmlsift, then Pulpie when htmlsift finds none),
html-to-markdown renders it, after tidy_main_html has fixed what the converter would get wrong. When
both models keep (almost) nothing, the page's visible text is served instead. Title, author, date etc.
come from the page's own markup (meta tags, Open Graph, JSON-LD).
"""
import io
import json
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import html_to_markdown
import lxml.etree
import lxml.html

from . import models
from .config import MIN_CHARS, FetchError, log

BLOCK_TAGS = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
              "header", "footer", "main", "aside", "nav", "table", "ul", "ol", "pre", "blockquote",
              "dd", "dt", "dl", "form", "figure", "figcaption", "hr", "td", "th"}


def html_text(html):
    """Visible text of static HTML with line breaks only at block elements (like innerText)."""
    try:
        doc = lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return ""
    for bad in doc.xpath("//script|//style|//noscript|//template|//svg|//head"):
        bad.drop_tree()
    for el in doc.iter():
        if not isinstance(el.tag, str):
            continue
        tag = el.tag.lower()
        if tag in BLOCK_TAGS:
            el.tail = "\n" + (el.tail or "")
        elif tag in ("td", "th"):
            el.tail = " " + (el.tail or "")
    lines = (re.sub(r"[ \t\r\f\v\xa0]+", " ", ln).strip() for ln in doc.text_content().split("\n"))
    return "\n".join(ln for ln in lines if ln)


# Query parameters that only track the visitor; dropped from links.
TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|dclid|msclkid|mc_cid|mc_eid|_ga|_gl|iid|ref_src|ref_url|"
                      r"cmpid|igshid|yclid|ocid|xtor)$", re.I)
# Often functional (GitHub ?ref=main), often tracking (Medium ?source=topic_portal---...): dropped only
# when the value looks machine-generated.
MAYBE_TRACKING = re.compile(r"^(source|src|ref|from|si|spm|campaign|origin)$", re.I)


def _looks_tracking(value):
    return len(value) > 24 or "---" in value or ":" in value or "|" in value


# The model has already selected the content, so the converter must not second-guess it: its default
# preprocessing drops <nav>/<header>/<form> with everything inside (whole pages when a site wraps its
# content in one), and hidden_content="drop" loses blocks hidden only on some screens (Tailwind
# "hidden md:block"). "reachable" keeps text a reader can get to, still not <template>/<noscript>.
H2M_OPTIONS = html_to_markdown.ConversionOptions(
    heading_style="atx", code_block_style="backticks", skip_images=True, bullets="-", compact_tables=True,
    hidden_content="reachable", preprocessing=html_to_markdown.PreprocessingOptions(enabled=False))


def clean_url(href, base):
    """Absolute URL without tracking parameters (None for javascript:/mailto: etc.)."""
    # WHATWG URL parsing (what browsers do): tabs/newlines anywhere in the href are dropped
    url = urljoin(base, re.sub(r"[\t\n\r]", "", href).strip())
    sp = urlsplit(url)
    if sp.scheme not in ("http", "https"):
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(sp.query, keep_blank_values=True)
                       if not TRACKING.match(k) and not (MAYBE_TRACKING.match(k) and _looks_tracking(v))])
    return urlunsplit((sp.scheme, sp.netloc, sp.path, query, sp.fragment))


BLOCKS = ("p", "div", "section", "article", "main", "td", "li", "figure", "body")


def in_running_text(img):
    """True if the image illustrates article text (<figure> in a text block, or a block with real
    prose around it) rather than a teaser card on a front page (link/list-item, little text)."""
    if next(img.iterancestors("a"), None) is not None:
        return False
    block = next((a for a in img.iterancestors() if a.tag in BLOCKS and a.tag != "figure"), None)
    if block is None or block.tag == "li":
        return False
    return len(" ".join(block.text_content().split())) >= 400


def in_page(href, base):
    """True for a link to this same page: "#x", or the page's own URL with or without a fragment
    (htmlsift makes every link absolute, so "#x" arrives as "https://site/page#x"; a sidebar TOC
    starts with a link to the page itself)."""
    href = href.strip()
    if href.startswith("#"):
        return True
    a, b = urlsplit(urljoin(base, href)), urlsplit(base)
    return a.netloc.lower() == b.netloc.lower() and a.path.rstrip("/") == b.path.rstrip("/") and a.query == b.query


def drop_tocs(doc, base):
    """Remove in-page tables of contents ("In this article", "Contents", "On this page"): a list of
    >= 3 items whose text is almost all in-page links, plus a short heading right before it.
    Wikipedia's reference list (back-links + citation text) is mostly plain text, so it stays."""
    for lst in list(doc.iter("ul", "ol")):
        if lst.getroottree().getroot() is not doc:
            continue  # inside a list already removed
        links = lst.xpath(".//a[@href]")
        # .//li: a TOC fragment can nest one item per level (ul > li > ul > li > ul > li*N)
        if len(lst.xpath(".//li")) < 3 or not links or not all(in_page(a.get("href"), base) for a in links):
            continue
        text = len(" ".join(lst.text_content().split()))
        if sum(len(" ".join(a.text_content().split())) for a in links) < 0.9 * text:
            continue
        prev = lst.getprevious()
        # the TOC's title: a short heading (may itself link to the site's contents page) or a short
        # link-less label
        if prev is not None and len(prev.text_content().split()) <= 4 and not prev.xpath(".//img") and (
                prev.tag in ("h1", "h2", "h3", "h4", "h5", "h6")
                or prev.tag in ("p", "div", "strong") and not prev.xpath(".//a")):
            prev.drop_tree()
        lst.drop_tree()


# Not <p>/<ul>: Word/Confluence/CMS data tables wrap every cell's text in <p> (WebMainBench lost
# 52 table rows on one page to that rule).
CELL_BLOCKS = ".//h1|.//h2|.//h3|.//h4|.//h5|.//h6"


def _rows(t):
    return t.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr")


def is_layout_table(t):
    """Layout (not data) table, Readability-style: role=presentation, a short (<= 5 rows) wrapper of
    another table, one column, headings inside cells, or a short table (<= 3 rows) with a prose-sized cell
    (paulgraham.com: the whole essay in one cell of a one-row table). A table with th/thead/caption
    is data; data tables with long descriptions have many rows."""
    if (t.get("role") or "").lower() in ("presentation", "none"):
        return True
    rows = _rows(t)
    if t.xpath(".//table") and len(rows) <= 5:
        return True  # page skeleton (header/nav/content/footer); a long table with a nested one is data
    if t.xpath(".//th|./thead|./caption"):
        return False
    cells = [c for r in rows for c in r if c.tag in ("td", "th")]
    if not cells or max(sum(1 for c in r if c.tag in ("td", "th")) for r in rows) <= 1:
        return True
    if any(c.xpath(CELL_BLOCKS) for c in cells):
        return True
    return len(rows) <= 3 and any(len(" ".join(c.text_content().split())) > 400 for c in cells)


def unwrap_layout_tables(doc):
    """Layout tables -> plain blocks, innermost first (an inner data table survives its wrapper);
    the converter would otherwise render the whole page as one Markdown table row."""
    for t in reversed(list(doc.iter("table"))):
        if not is_layout_table(t):
            continue
        for el in list(t.iter("colgroup", "col", "tbody", "thead", "tfoot", "tr", "td", "th")):
            if next(el.iterancestors("table"), None) is not t:
                continue  # belongs to a nested data table
            if el.tag in ("colgroup", "col"):
                el.drop_tree()
            elif el.tag in ("tbody", "thead", "tfoot"):
                el.drop_tag()
            else:
                el.tag = "div"
                for attr in ("colspan", "rowspan", "width", "valign", "align"):
                    el.attrib.pop(attr, None)
        t.tag = "div"
        for attr in ("role", "border", "cellpadding", "cellspacing", "width"):
            t.attrib.pop(attr, None)


def split_at_nested_tables(t):
    """Markdown has no nested tables, and html-to-markdown renders a table holding one as a bullet
    list (Wikipedia: a route map inside an infobox row). Cut the outer table at each row that holds a
    table: rows before -> a table, that row's cells -> blocks (the inner table among them), rows after
    -> a table."""
    rows = _rows(t)
    if not any(r.xpath(".//table") for r in rows):
        return
    out = lxml.html.Element("div")
    for cap in t.xpath("./caption"):
        cap.tag = "p"
        out.append(cap)
    run = []

    def flush():
        if run:
            part = lxml.html.Element("table", {k: v for k, v in t.attrib.items()})
            body = lxml.etree.SubElement(part, "tbody")
            body.extend(run)
            out.append(part)
            run.clear()

    for r in rows:
        if not r.xpath(".//table"):
            run.append(r)
            continue
        flush()
        for cell in (c for c in r if c.tag in ("td", "th")):
            block = lxml.etree.SubElement(out, "div")
            block.text = cell.text
            block.extend(list(cell))
    flush()
    out.tail = t.tail
    t.getparent().replace(t, out)


MAX_SPAN = 50  # rowspan/colspan beyond this are malformed markup, not layout


def _span(cell, attr):
    try:
        return max(1, min(MAX_SPAN, int((cell.get(attr) or "1").strip())))
    except ValueError:
        return 1


def flatten_data_table(t):
    """Make a data table a plain rectangular grid before conversion: rowspan/colspan become empty
    cells, and the presentational border/cellpadding/cellspacing go. html-to-markdown renders a
    border="0" table with merged cells as a bullet list (one item per row, the columns lost: Word and
    CMS tables, which almost always carry border="0"), and with rowspan it drops the last cell of
    each spanned row. Empty cells instead of repeating the merged value: a reader sees the value once,
    as in the page."""
    for attr in ("border", "cellpadding", "cellspacing"):
        t.attrib.pop(attr, None)
    pending = {}  # column -> how many more rows a rowspan from above still covers
    for tr in _rows(t):
        cells = [c for c in tr if c.tag in ("td", "th")]
        grid, col = [], 0
        for cell in cells:
            while pending.get(col):  # column taken by a rowspan from above
                pending[col] -= 1
                grid.append(None)
                col += 1
            rs, cs = _span(cell, "rowspan"), _span(cell, "colspan")
            grid += [cell] + [None] * (cs - 1)
            if rs > 1:
                pending.update({col + k: rs - 1 for k in range(cs)})
            col += cs
        last = max((c for c, n in pending.items() if n), default=-1)
        while col <= last:  # rowspans from above to the right of this row's cells
            if pending.get(col):
                pending[col] -= 1
            grid.append(None)
            col += 1
        if all(g is not None for g in grid) and not any(c.get("rowspan") or c.get("colspan") for c in cells):
            continue
        for cell in cells:
            cell.attrib.pop("rowspan", None)
            cell.attrib.pop("colspan", None)
            tr.remove(cell)
        tr.extend(g if g is not None else lxml.html.Element("td") for g in grid)
    # short rows padded to the widest one: the converter lists a table with ragged rows too
    widths = [(tr, sum(1 for c in tr if c.tag in ("td", "th"))) for tr in _rows(t)]
    width = max((n for _, n in widths), default=0)
    for tr, n in widths:
        tr.extend(lxml.html.Element("td") for _ in range(width - n))
    # html-to-markdown also lists header-less tables it takes for navigation (many links: metadata
    # tables) or layout (border="0" with merged cells); a <th> row turns those heuristics off. The
    # Markdown is the same: GFM makes the first row the header anyway.
    if widths and not any(c.tag == "th" for tr, _ in widths for c in tr):
        for c in widths[0][0]:
            if c.tag == "td":
                c.tag = "th"


def tidy_main_html(html, base):
    """Fix up the model's main-content HTML before Markdown conversion:
    - forms: unwrapped (the converter would drop their whole content), controls removed;
    - in-page tables of contents removed, layout tables unwrapped into blocks;
    - code: lines kept as separate elements inside <pre> (react.dev & co.) get real newlines;
    - images: replaced by their alt text in italics when it reads like a caption (>= 4 words) and
      the image sits in running text (see in_running_text: not in a teaser card, where alt is a
      photo description);
    - links: in-page anchors and "¶" permalinks unwrapped/removed, links left without text (e.g.
      avatar links once their image is gone) removed, others absolute and untracked."""
    try:
        doc = lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return html
    if doc.tag == "table":  # a lone table parses as the root; the table steps below need a parent
        wrapper = lxml.html.Element("div")
        wrapper.append(doc)
        doc = wrapper
    # html-to-markdown drops everything inside <form> (ASP.NET pages wrap the whole page in one),
    # so unwrap forms and remove the controls themselves.
    for el in list(doc.iter("select", "option", "input", "button", "textarea")):
        el.drop_tree()
    for form in list(doc.iter("form")):
        form.drop_tag()
    drop_tocs(doc, base)
    unwrap_layout_tables(doc)
    for t in list(doc.iter("table")):  # what unwrap left are data tables; outer ones first
        if t.getparent() is not None:
            split_at_nested_tables(t)
    for t in doc.iter("table"):
        flatten_data_table(t)
    for el in doc.xpath("//video[@src]|//audio[@src]|//source[@src]|//iframe[@src]|//embed[@src]"):
        el.set("src", urljoin(base, re.sub(r"[\t\n\r]", "", el.get("src")).strip()))  # the converter renders these as links
    for pre in doc.iter("pre"):
        if "\n" in (pre.text_content() or "").strip():
            continue  # already has real line breaks
        # Inline line elements (<span class="line">) carry no break; block ones (<div>) are
        # already rendered as lines by the converter, adding "\n" there doubles the spacing.
        lines = [el for el in pre.iter() if el is not pre and isinstance(el.tag, str)
                 and el.tag not in ("div", "p", "br") and "line" in (el.get("class") or "").lower()]
        for el in lines:
            el.tail = "\n" + (el.tail or "")
    seen = set()
    for img in list(doc.iter("img")):
        alt = " ".join((img.get("alt") or "").split())
        parent = img.getparent()
        if parent is None:
            continue
        figure = next((p for p in img.iterancestors("figure")), None)
        has_caption = figure is not None and any(
            (fc.text_content() or "").strip() for fc in figure.iter("figcaption"))
        if len(alt.split()) >= 4 and alt.lower() not in seen and not has_caption and in_running_text(img):
            seen.add(alt.lower())
            em = lxml.html.Element("em")
            em.text = alt
            em.tail = img.tail
            parent.replace(img, em)
        else:
            img.drop_tree()
    for a in list(doc.iter("a")):
        text = (a.text_content() or "").strip()
        href = (a.get("href") or "").strip()
        if not text or text in ("¶", "#", "§") or "headerlink" in (a.get("class") or ""):
            a.drop_tree()
        elif not href or in_page(href, base):
            a.drop_tag()  # keep the text, drop the in-page link (heading anchors, footnote refs)
        else:
            url = clean_url(href, base)
            if url is None:
                a.drop_tag()
            else:
                a.set("href", url)
                for attr in ("title", "rel", "target"):
                    a.attrib.pop(attr, None)
    return lxml.html.tostring(doc, encoding="unicode")


_TABLE_SEP = re.compile(r"^\s*\|(?:\s*:?-{3,}:?\s*\|)+\s*$")


def separate_tables(lines):
    """A blank line between two tables the converter emitted back to back (a table taken out of a cell
    next to the rest of its outer table, inside a list item): GFM would read them as one table."""
    out = []
    for i, ln in enumerate(lines):
        if (out and out[-1].lstrip().startswith("|") and ln.lstrip().startswith("|")
                and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1])):
            out.append("")
        out.append(ln)
    return out


def html_to_md(html, base):
    md = html_to_markdown.convert(tidy_main_html(html, base), H2M_OPTIONS).content
    md = "\n".join(separate_tables([ln.rstrip() for ln in md.splitlines()]))
    return re.sub(r"\n{3,}", "\n\n", md).strip()


_BASE_HREF = re.compile(r"<base\b[^>]*?\bhref\s*=\s*[\"']?([^\"'\s>]+)", re.I)


def page_base(html, url):
    """Base URL for the page's relative links: its <base href> (resolved against the URL), else the URL.
    Taken from the original page because the extractors return body content without <head>."""
    m = _BASE_HREF.search(html[:200_000])
    return urljoin(url, m.group(1)) if m else url



def found_nothing(res, md, full):
    """True when htmlsift evidently missed the main content: no block over threshold (max_prob < 0.5),
    or the result is a tiny share of a big page (one teaser of a front page)."""
    if res is None or md is None:
        return True
    if res.get("max_prob", 1.0) < 0.5:
        return True
    return len(full) > 5000 and len(md) < 0.05 * len(full)


def run_model(model, html, url):
    """(markdown or None, raw response) from one model; None when the model failed."""
    try:
        res = model.run(html)
    except Exception as e:  # tokenizer/model failure on a weird page
        log.warning("%s failed on %s: %r", type(model).__name__, url, e)
        return None, None
    md = html_to_md(res["html"], page_base(html, url)) if res["html"].strip() else ""
    return md, res


def extract(html, url, fallback_text=""):
    """Returns (markdown, method, meta). fallback_text = the page's visible text.
    Blocking (model call / parsing): call it via asyncio.to_thread from async code."""
    full = fallback_text.strip()
    md, method = None, "htmlsift"
    if html:
        md, res = run_model(models.htmlsift, html, url)
        if models.pulpie.ex is not None and found_nothing(res, md, full):
            md2, _ = run_model(models.pulpie, html, url)
            if md2 is not None and len(md2) > len(md or ""):
                md, method = md2, "pulpie"
    if md is None or (len(md) < MIN_CHARS and len(full) > len(md)):  # the models kept (almost) nothing
        md, method = full, "innertext"
    meta = page_meta(html) if html else {}
    if meta.get("title") and not re.search(r"^# ", md[:1000], re.M):
        md = f"# {meta['title']}\n\n{md}"
    return md.strip(), method, meta


# ---------------------------------------------------------------- metadata
_META_KEYS = {
    "title": ("og:title", "twitter:title"),
    "description": ("description", "og:description", "twitter:description"),
    "author": ("author", "article:author", "parsely-author", "dc.creator"),
    "date": ("article:published_time", "date", "pubdate", "publishdate", "dc.date", "dc.date.issued",
             "datepublished", "parsely-pub-date"),
    "sitename": ("og:site_name", "application-name"),
}


def _ld_items(doc):
    """Every JSON-LD object on the page (lists and @graph flattened)."""
    for script in doc.xpath('//script[@type="application/ld+json"]'):
        try:
            data = json.loads(script.text or "")
        except ValueError:
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                yield item
                if isinstance(item.get("@graph"), list):
                    stack.extend(item["@graph"])


def _ld_name(value):
    """Name(s) from a JSON-LD author/publisher value: "x", {"name": "x"} or a list of those."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get("name") if isinstance(value.get("name"), str) else None
    if isinstance(value, list):
        names = [n for n in map(_ld_name, value) if n]
        return ", ".join(names) or None
    return None


def page_meta(html):
    """{"title", "author", "date", "description", "language", "sitename"} from the page's markup,
    only the keys found. Meta tags first, then JSON-LD, then <title> / <html lang>."""
    try:
        doc = lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return {}
    tags = {}
    for m in doc.xpath("//meta[@content]"):
        key = (m.get("property") or m.get("name") or m.get("itemprop") or "").strip().lower()
        val = " ".join(re.sub(r"<[^>]+>", " ", m.get("content")).split())  # some sites put HTML in there
        if key and val and key not in tags:
            tags[key] = val
    meta = {}
    for field, keys in _META_KEYS.items():
        val = next((tags[k] for k in keys if k in tags), None)
        if field == "author" and val and val.startswith(("http://", "https://")):
            val = None  # article:author is often a profile URL
        if val:
            meta[field] = val
    for item in _ld_items(doc):
        if "date" not in meta and isinstance(item.get("datePublished"), str):
            meta["date"] = item["datePublished"]
        if "author" not in meta and _ld_name(item.get("author")):
            meta["author"] = _ld_name(item["author"])
        if "sitename" not in meta and _ld_name(item.get("publisher")):
            meta["sitename"] = _ld_name(item["publisher"])
        if "title" not in meta and isinstance(item.get("headline"), str):
            meta["title"] = " ".join(item["headline"].split())
    if "title" not in meta:
        title = doc.findtext(".//title")
        if title and title.strip():
            meta["title"] = " ".join(title.split())
    lang = doc.get("lang") or doc.get("xml:lang")
    if lang:
        meta["language"] = lang.strip()
    return meta


def extract_pdf(data):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    text = "\n\n".join((p.extract_text() or "").strip() for p in reader.pages)
    meta = {}
    info = reader.metadata
    if info and info.title:
        meta["title"] = str(info.title)
    if info and info.author:
        meta["author"] = str(info.author)
    return text.strip(), meta


def decode(ctype, body):
    charset = "utf-8"
    if "charset=" in ctype:
        charset = ctype.split("charset=")[-1].split(";")[0].strip().strip('"') or "utf-8"
    try:
        return body.decode(charset, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def is_html(ctype, text):
    return "html" in ctype or (("xml" in ctype or not ctype) and "<html" in text[:2000].lower())


def from_raw(url, ctype, body):
    """Raw HTTP body -> (markdown, method, meta) by content type."""
    if "pdf" in ctype or body[:5] == b"%PDF-":
        text, meta = extract_pdf(body)
        return text, "pypdf", meta
    text = decode(ctype, body)
    if is_html(ctype, text):
        return extract(text, url, html_text(text))
    if ctype.startswith("text/") or "json" in ctype or "xml" in ctype:
        return text.strip(), "raw", {}
    raise FetchError(f"unsupported content-type: {ctype or 'unknown'}")
