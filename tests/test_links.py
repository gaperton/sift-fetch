"""Teaser cards on front pages: links around whole cards (split_block_links) and card links the model
dropped (restore_card_links). Each case is one we hit on a real page."""
import pytest

from sift_fetch.html.extract import html_to_md, restore_card_links

BASE = "https://example.com/"


def md(html):
    return html_to_md(html, BASE)


def test_block_card_link_moves_to_the_headline():
    # CNN: <a> around headline and description blocks rendered as one link with both texts
    out = md('<a href="/story"><div class="container__headline"><span>Headline here</span></div>'
             '<div class="container__description">Description text</div></a>')
    assert out == "[Headline here](https://example.com/story)\n\nDescription text"


def test_heading_inside_card_link():
    # BBC
    out = md('<a href="/b"><h2>BBC headline</h2><p>BBC description</p></a>')
    assert out == "## [BBC headline](https://example.com/b)\n\nBBC description"


def test_headline_block_without_children_is_still_chosen():
    # an lxml element without children is falsy: `next(...) or leaves[0]` picked the photo credit
    out = md('<a href="/s"><div class="credit">Photo: Someone</div><div class="headline">Headline</div><div>Desc</div></a>')
    assert "[Headline](https://example.com/s)" in out
    assert "[Photo: Someone]" not in out


def test_inline_card_with_role_heading():
    # ExploreBoston: a card made of spans, the headline a <span role="heading">
    out = md('<a class="card" href="https://news.example/1"><span class="bd"><span class="kick">Local</span>'
             '<span class="ttl" role="heading" aria-level="3">Medical examiner reveals cause</span>'
             '<span class="mt"><span class="src">via Boston 25 News</span><span class="ag"> · <time>3h ago</time></span></span>'
             '<span class="also">Also reported by Boston.com</span></span></a>')
    assert "### [Medical examiner reveals cause](https://news.example/1)" in out
    assert "3h ago Also reported" in out  # spans kept apart
    assert "LocalMedical" not in out


def test_plain_link_is_left_alone():
    assert md('<p>See <a href="/x">this page</a> for more.</p>') == "See [this page](https://example.com/x) for more."


# ---------------------------------------------------------------- restore_card_links
def card(headline, links_html, kicker=""):
    return (f'<li><div class="card"><div class="body"><h3>{kicker}<span>{headline}</span></h3></div>'
            f"{links_html}</div></li>")


def page(*cards):
    return "<html><body><ul>" + "".join(cards) + "</ul></body></html>"


def selected(*headlines):
    return "<div><ul>" + "".join(f"<li><h3>{h}</h3></li>" for h in headlines) + "</ul></div>"


def linked(html, headline):
    """The href restore_card_links gave the selected heading, or None."""
    import lxml.html
    for h in lxml.html.fromstring(html).iter("h3"):
        if headline in h.text_content():
            a = h.find(".//a")
            return a.get("href") if a is not None else None
    raise AssertionError("heading not found")


def test_overlay_link_labelled_with_the_headline():
    # Guardian: an empty <a aria-label="headline"> laid over the card; the model drops it
    p = page(card("The battle to succeed France's richest man",
                  '<a href="/business/arnault" aria-label="The battle to succeed France\'s richest man"></a>'))
    out = restore_card_links(selected("The battle to succeed France's richest man"), p)
    assert linked(out, "battle") == "/business/arnault"


def test_kicker_on_one_side_only():
    p = page(card("AI labs sitting on bombshell revelations, experts warn",
                  '<a href="/tech/ai-labs" aria-label="AI labs sitting on bombshell revelations, experts warn"></a>',
                  kicker="Exclusive"))
    out = restore_card_links(selected("AI labs sitting on bombshell revelations, experts warn"), p)
    assert linked(out, "AI labs") == "/tech/ai-labs"


@pytest.mark.parametrize("links_html", [
    '<a href="https://twitter.com/share?u=x"><i class="icon"></i></a>',                    # unlabelled: share button
    '<a href="/w/index.php?title=X&action=edit&section=2" title="Edit section: Dataset preprocessing">edit</a>',
    '<a href="/related" aria-label="Could AI break encryption? An explainer for everyone">Explainer</a>',  # another story
])
def test_links_that_are_not_the_cards_own(links_html):
    p = page(card("Dataset preprocessing and related matters", links_html))
    out = restore_card_links(selected("Dataset preprocessing and related matters"), p)
    assert linked(out, "Dataset preprocessing") is None


def test_short_label_inside_a_long_headline_does_not_match():
    # a tag "Hot Cross Buns" is not the post "Hot Cross Buns and a Bread & Butter Pudding"
    p = page(card("Hot Cross Buns and a Bread & Butter Pudding", '<a href="/tag/hot-cross-buns">Hot Cross Buns</a>'))
    out = restore_card_links(selected("Hot Cross Buns and a Bread & Butter Pudding"), p)
    assert linked(out, "Hot Cross Buns") is None


def test_section_with_many_links_is_not_a_card():
    # Wikipedia: going up from a section heading reaches the article body and its in-text links
    in_text = "".join(f'<a href="/wiki/T{i}">Topic {i}</a> ' for i in range(13))
    p = (f"<html><body><div><h3><span>Synthetic training data</span></h3><p>{in_text}"
         f'<a href="/wiki/Synthetic_data">Synthetic training data</a></p></div></body></html>')
    out = restore_card_links(selected("Synthetic training data"), p)
    assert linked(out, "Synthetic") is None


def test_selection_without_bare_headings_is_returned_unchanged():
    sel = '<div><h3><a href="/x">Linked already</a></h3></div>'
    assert restore_card_links(sel, "<html><body></body></html>") == sel
