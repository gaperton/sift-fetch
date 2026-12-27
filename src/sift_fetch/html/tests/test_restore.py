"""restore.py: cells and rows the model pruned out of a data table it kept."""
import lxml.html

from sift_fetch.html.restore import ATTR, restore as restore_tables, snapshot


def pruned(html, drop):
    """snapshot -> drop the elements matching each xpath (as pruning would) -> restore. Returns the tree."""
    root = lxml.html.fromstring(html)
    original = snapshot(root)
    for xp in drop:
        for el in root.xpath(xp):
            el.drop_tree()
    restore_tables(root, original)
    return root


def rows_text(root):
    return [[" ".join(c.text_content().split()) for c in tr if c.tag in ("td", "th")] for tr in root.iter("tr")]


HN = ("<div><table>" + "".join(
    f'<tr class="athing"><td class="rank">{i}.</td><td class="votelinks">^</td><td class="title">Story {i}</td></tr>'
    f'<tr><td colspan="2"></td><td class="subtext">{i}0 points | {i} comments</td></tr>'
    for i in range(1, 6)) + "</table></div>")


def test_cells_and_rows_come_back():
    # Hacker News: the model kept the story rows without their rank/vote cells and most subtext rows
    root = pruned(HN, ["//td[@class='votelinks']", "//td[@class='rank'][not(text()='1.')]",
                       "//tr[td[@class='subtext']][position() > 1]"])
    rows = rows_text(root)
    assert len(rows) == 10
    assert rows[0] == ["1.", "^", "Story 1"]
    assert rows[2] == ["2.", "^", "Story 2"]  # cells back in their columns
    assert rows[5] == ["", "30 points | 3 comments"]


def test_ids_are_removed():
    root = pruned(HN, ["//td[@class='votelinks']"])
    assert not root.xpath(f"//*[@{ATTR}]")


def test_rows_need_enough_of_the_table_kept():
    # one row of ten kept: a single row of a table is not evidence the table is content
    html = "<div><table>" + "".join(f"<tr><td>{i}</td><td>row {i}</td></tr>" for i in range(10)) + "</table></div>"
    root = pruned(html, ["//tr[position() > 1]", "//tr[1]/td[1]"])
    assert rows_text(root) == [["0", "row 0"]]  # its own cell comes back, the other rows do not


def test_layout_table_is_not_restored():
    # "menu | article | ads" in one row: the model kept the article cell only
    html = (f"<div><table><tr><td>Menu</td><td>{'article text ' * 50}</td><td>Ads</td></tr></table></div>")
    root = pruned(html, ["//td[text()='Menu']", "//td[text()='Ads']"])
    assert "Menu" not in root.text_content() and "Ads" not in root.text_content()


def test_table_holding_tables_is_not_restored():
    inner = "<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr></table>"
    html = (f"<div><table><tr><td>nav</td><td>{inner}</td></tr><tr><td>footer</td><td>links</td></tr>"
            f"<tr><td>x</td><td>y</td></tr></table></div>")
    root = pruned(html, ["//td[text()='nav']", "//tr[td[text()='footer']]"])
    assert "nav" not in root.text_content() and "footer" not in root.text_content()
