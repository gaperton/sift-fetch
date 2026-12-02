"""Loaders for the regression datasets in this folder (see README.md). Standard library only.

    from loaders import pages, ground_truth
    for page_id, url, html in pages("wcxb"): ...
    gt = ground_truth("wcxb")[page_id]

Datasets: "wcxb" (511 pages), "wmb" (545), "snap" (42). Page ids are strings.
All three are downloaded by fetch.py (snap from the gaperton/sift-fetch-tests repository).
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
WCXB = os.path.join(HERE, "wcxb")
WMB = os.path.join(HERE, "wmb", "WebMainBench_545.jsonl")
SNAP = os.path.join(HERE, "snapshots")
NAMES = ("wcxb", "wmb", "snap")


def _need(path, ds):
    if not os.path.exists(path):
        raise FileNotFoundError(f"{ds} is not downloaded: run python bench/data/fetch.py {ds}")


def _wmb_rows():
    _need(WMB, "wmb")
    with open(WMB, encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def _snap_manifest():
    """Manifest entries that have a saved page (3 of the 45 don't: a PDF and two anti-bot blocks)."""
    _need(os.path.join(SNAP, "manifest.json"), "snap")
    with open(os.path.join(SNAP, "manifest.json"), encoding="utf-8") as f:
        return [m for m in json.load(f) if os.path.exists(os.path.join(SNAP, f"{m['id']}.html"))]


def pages(ds):
    """Yields (page_id, url, html), in a stable order."""
    if ds == "wcxb":
        _need(os.path.join(WCXB, "ground-truth"), "wcxb")
        for fn in sorted(os.listdir(os.path.join(WCXB, "ground-truth"))):
            pid = fn[:-len(".json")]
            with open(os.path.join(WCXB, "ground-truth", fn), encoding="utf-8") as f:
                url = json.load(f)["url"]
            with open(os.path.join(WCXB, "html", pid + ".html"), encoding="utf-8", errors="replace") as f:
                yield pid, url, f.read()
    elif ds == "wmb":
        for r in _wmb_rows():
            yield r["track_id"], r["url"], r["html"]
    elif ds == "snap":
        for m in _snap_manifest():
            with open(os.path.join(SNAP, f"{m['id']}.html"), encoding="utf-8") as f:
                yield m["id"], m["url"], f.read()
    else:
        raise ValueError(f"unknown dataset {ds!r}, expected one of {NAMES}")


def ground_truth(ds):
    """{page_id: reference}, as the datasets define it:
      wcxb: {"text": main content (plain text), "with": [snippets that must be in the output],
             "without": [snippets that must not be], "page_type": article/forum/product/...}
      wmb:  {"markdown": reference Markdown, "level": simple/mid/hard, "language": ...}
      snap: {"must": [phrases the main content contains], "category": docs/article/landing/...}
            (no full reference text: these are compared between versions, or by an LLM judge)"""
    gt = {}
    if ds == "wcxb":
        _need(os.path.join(WCXB, "ground-truth"), "wcxb")
        for fn in os.listdir(os.path.join(WCXB, "ground-truth")):
            with open(os.path.join(WCXB, "ground-truth", fn), encoding="utf-8") as f:
                g = json.load(f)
            G = g["ground_truth"]
            gt[fn[:-len(".json")]] = {
                "text": G.get("main_content") or "", "with": G.get("with") or [],
                "without": G.get("without") or [],
                "page_type": (g.get("_internal", {}).get("page_type", {}) or {}).get("primary", "?")}
    elif ds == "wmb":
        for r in _wmb_rows():
            gt[r["track_id"]] = {"markdown": r["groundtruth_content"] or "", "level": r["meta"].get("level") or "?",
                                 "language": r["meta"].get("language")}
    elif ds == "snap":
        for m in _snap_manifest():
            gt[m["id"]] = {"must": m.get("must") or [], "category": m.get("cat")}
    else:
        raise ValueError(f"unknown dataset {ds!r}, expected one of {NAMES}")
    return gt
