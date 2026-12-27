"""Visible text, URLs, in-page TOCs, and when the main model "found nothing" (extract.py)."""
import pytest

from sift_fetch.html.extract import clean_url, drop_tocs, found_nothing, html_text, html_to_md, in_page

BASE = "https://example.com/docs/page"


def test_html_text_keeps_a_table_row_on_one_line():
    # td/th were also in BLOCK_TAGS, so the cell branch never ran and rows came out one cell per line
    text = html_text("<table><tr><td>1.</td><td>Title</td><td>507 points</td></tr>"
                     "<tr><td>2.</td><td>Other</td></tr></table><p>after</p>")
    assert text == "1. Title 507 points\n2. Other\nafter"


def test_html_text_drops_scripts_and_styles():
    assert html_text("<div>a<script>var x=1</script><style>p{}</style>b</div>") == "ab"


@pytest.mark.parametrize("href, expected", [
    ("/x?utm_source=feed&id=3", "https://example.com/x?id=3"),
    ("https://github.com/o/r?ref=main", "https://github.com/o/r?ref=main"),           # functional ref kept
    ("/p?source=topic_portal---------3-----", "https://example.com/p"),                # machine-made dropped
    ("javascript:void(0)", None),
    ("mailto:a@b.c", None),
])
def test_clean_url(href, expected):
    assert clean_url(href, BASE) == expected


@pytest.mark.parametrize("href, same", [("#intro", True), ("https://example.com/docs/page#x", True),
                                        ("/docs/page/", True), ("/docs/other", False)])
def test_in_page(href, same):
    assert in_page(href, BASE) is same


def test_in_page_toc_is_removed_with_its_title():
    import lxml.html
    doc = lxml.html.fromstring('<div><h2>On this page</h2><ul><li><a href="#a">A</a></li><li><a href="#b">B</a></li>'
                               '<li><a href="#c">C</a></li></ul><p>Body text</p></div>')
    drop_tocs(doc, BASE)
    assert " ".join(doc.text_content().split()) == "Body text"


def test_reference_list_is_not_a_toc():
    out = html_to_md('<ol><li><a href="#r1">^</a> Smith, J. A long citation text here.</li>'
                     '<li><a href="#r2">^</a> Doe, A. Another citation text.</li>'
                     '<li><a href="#r3">^</a> Roe, B. Third citation text.</li></ol>', BASE)
    assert "Smith" in out and "Roe" in out


@pytest.mark.parametrize("max_prob, md_len, full_len, nothing", [
    (0.3, 2000, 10000, True),     # no block over the threshold
    (0.88, 2000, 10000, True),    # not sure enough (Al Jazeera's front page: one teaser at 0.88)
    (0.95, 200, 10000, True),     # one teaser of a big front page
    (0.95, 2000, 10000, False),
    (0.95, 200, 3000, False),     # small page: a short result can be the whole content
])
def test_found_nothing(max_prob, md_len, full_len, nothing):
    assert found_nothing({"max_prob": max_prob}, "x" * md_len, "y" * full_len) is nothing


def test_toc_is_removed_from_a_fragment_too():
    # Pulpie returns a fragment; lxml roots it in an implied <html>, which hid every list from drop_tocs
    out = html_to_md('<div><h2>On this page</h2><ul><li><a href="#a">A</a></li><li><a href="#b">B</a></li>'
                     '<li><a href="#c">C</a></li></ul><p>Body text</p></div>', BASE)
    assert out == "Body text"


def test_nested_toc_is_removed_once():
    out = html_to_md('<div><p>Intro</p><h3>Contents</h3><ul><li><a href="#a">A</a><ul><li><a href="#a1">A1</a></li>'
                     '<li><a href="#a2">A2</a></li></ul></li><li><a href="#b">B</a></li></ul><p>Body</p></div>', BASE)
    assert out == "Intro\n\nBody"
