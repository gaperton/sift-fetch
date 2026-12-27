"""Table conversion: what html-to-markdown gets wrong and tidy_main_html works around (extract.py), and
the layout/data split (tables.py). Each case is one we hit on a real page."""
import lxml.html
import pytest

from sift_fetch.html.extract import html_to_md, separate_tables
from sift_fetch.html.tables import is_layout_table

BASE = "https://example.com/page"


def md(html):
    return html_to_md(html, BASE)


def table_lines(text):
    return [ln for ln in text.splitlines() if ln.lstrip().startswith("|")]


def test_border0_with_rowspan_stays_a_table():
    # Word/CMS tables: html-to-markdown lists a border="0" table with merged cells, one item per row
    out = md('<table border="0"><tr><td>h1</td><td>h2</td><td>h3</td></tr>'
             '<tr><td rowspan="2">g</td><td>x</td><td>1</td></tr><tr><td>y</td><td>2</td></tr></table>')
    assert not out.startswith("-")
    assert "|  | y | 2 |" in out  # rowspan -> empty cell; the row's last cell is not dropped


def test_border0_with_colspan_stays_a_table():
    out = md('<table border="0"><tr><td colspan="2">head</td><td>h3</td></tr><tr><td>g</td><td>x</td><td>1</td></tr></table>')
    assert table_lines(out)[0].count("|") == 4  # 3 columns: the span became an empty cell
    assert "| g | x | 1 |" in out


def test_link_dense_table_without_header_stays_a_table():
    # html-to-markdown takes a header-less table full of links for navigation and lists it
    links = "".join(f'<a href="https://x/{i}">kw{i}</a>; ' for i in range(8))
    out = md(f"<table><tr><td>Title:</td><td>Doc</td><td>Keywords:</td><td>{links}</td></tr>"
             "<tr><td>Date:</td><td>2020</td><td>Type:</td><td>Report</td></tr></table>")
    assert out.startswith("| Title: | Doc |")


def test_ragged_rows_are_padded():
    out = md("<table><tr><td>Title:</td><td>X</td><td>Authors:</td><td>Y</td></tr><tr><td>Date</td><td>2020</td></tr></table>")
    assert "| Date | 2020 |  |  |" in out


def test_nested_table_is_taken_out_of_its_cell():
    # Wikipedia: a route map table inside an infobox row; GFM has no nested tables
    rows = "".join(f"<tr><td>k{i}</td><td>v{i}</td></tr>" for i in range(5))
    out = md(f"<table><tr><th colspan=2>Overview</th></tr>{rows}<tr><td colspan=2>Route map"
             "<table><tr><td>River</td><td>0 mi</td></tr><tr><td>Steelton</td><td>3 mi</td></tr></table></td></tr>"
             "<tr><td>Length</td><td>52 mi</td></tr></table>")
    assert "| k0 | v0 |" in out
    assert "| River | 0 mi |" in out and "| Steelton | 3 mi |" in out
    assert "Route map" in out and "| Length | 52 mi |" in out
    # three separate tables, each with its own separator row
    assert sum(1 for ln in out.splitlines() if set(ln.replace(" ", "")) <= set("|-") and "---" in ln) == 3


def test_lone_table_fragment():
    # a fragment that is just a table parses as the root element; the table steps need a parent
    out = md('<table border="0"><tr><td rowspan="2">a</td><td>b</td></tr><tr><td>c</td></tr></table>')
    assert out.splitlines()[0] == "| a | b |" and "|  | c |" in out


def test_spacer_rows_are_dropped():
    # Hacker News separates stories with empty rows
    out = md('<table><tr><td>1.</td><td>Story</td></tr><tr class="spacer"><td></td><td></td></tr>'
             "<tr><td>2.</td><td>Other</td></tr></table>")
    assert "|  |  |" not in out
    assert len(table_lines(out)) == 3


def test_back_to_back_tables_are_separated():
    lines = ["| a | b |", "| --- | --- |", "| 1 | 2 |", "| c | d |", "| --- | --- |", "| 3 | 4 |"]
    assert separate_tables(lines) == lines[:3] + [""] + lines[3:]


def test_layout_wrapper_is_unwrapped_and_inner_table_kept():
    out = md("<table><tr><td>Header</td></tr><tr><td><table><tr><th>a</th><th>b</th></tr>"
             "<tr><td>1</td><td>2</td></tr></table></td></tr></table>")
    assert out.startswith("Header")
    assert "| a | b |" in out and "| 1 | 2 |" in out


def test_thumbnail_cards_are_not_tables():
    # 0.3.0 regression: split_block_links unwrapped the <a> around each card, exposing its layout table
    card = ('<a href="https://x/{0}.mp3"><table border="0" width="100%"><tr><td width="150"><img src="i.png"></td>'
            '<td><p><a href="https://x/{0}.mp3">Episode {0}</a></p><p>February 3rd, 2017</p></td></tr></table></a>')
    out = md("<div>" + "".join(card.format(i) for i in range(3)) + "</div>")
    assert not table_lines(out)
    assert "[Episode 1](https://x/1.mp3)" in out and "February 3rd, 2017" in out


def table(html):
    return lxml.html.fromstring(html)


@pytest.mark.parametrize("html, layout", [
    ('<table role="presentation"><tr><td>a</td><td>b</td></tr></table>', True),
    ("<table><tr><td>one column</td></tr><tr><td>only</td></tr></table>", True),
    ("<table><tr><td><h2>Heading in a cell</h2></td><td>x</td></tr></table>", True),
    (f"<table><tr><td>Row</td><td>{'word ' * 90}</td></tr></table>", True),  # an essay in one cell
    ("<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr></table>", False),
    ("<table><tr><td>1.</td><td>First</td><td>507</td></tr><tr><td>2.</td><td>Second</td><td>300</td></tr></table>", False),
    # a thumbnail next to its text, one table per item (wvinbath.com podcast list: 50 one-row tables)
    ('<table><tr><td><img src="t.png"></td><td><p>Episode</p><p>Feb 3, 2017</p></td></tr></table>', True),
    ("<table><tr><td>Price</td><td>$5</td></tr></table>", False),  # one row, every cell has text
])
def test_is_layout_table(html, layout):
    assert is_layout_table(table(html)) is layout
