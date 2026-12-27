"""Where tables get lost: WebMainBench pages whose reference Markdown has tables, every reference table
scored at each stage of the pipeline (bench/metrics.py table_score), and each table's loss attributed
to the first stage that breaks it.

    S0 raw    the page HTML (upper bound: is the table in the page at all, as a <table>?)
    S1 model  the main-content HTML the model selects, as extract() chooses it, after restore.py put
              back pruned cells/rows
    S2 tidy   after extract.tidy_main_html (layout tables unwrapped, data tables flattened, ...)
    S3 md     the Markdown (html-to-markdown and post-processing)

    python -m sift_fetch.html.tables_bench [--worst N] [--json OUT]

bench/eval.py scores the final output's tables too (wmb.tables_*); this is the diagnostic view.
"""
import argparse
import json
import os
import sys
import warnings
from collections import Counter
from typing import Any

from .runtime import HtmlRuntime
from .extract import html_to_md, page_base, tidy_main_html

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
BENCH = os.path.join(ROOT, "bench")
sys.path.insert(0, BENCH)
sys.path.insert(0, os.path.join(BENCH, "data"))
import metrics  # noqa: E402
from loaders import ground_truth, pages  # noqa: E402

STAGES = ("S0_raw", "S1_model", "S2_tidy", "S3_md")


def html_text(fragment):
    import lxml.html
    try:
        return metrics.norm_cell(lxml.html.fromstring(f"<div>{fragment}</div>").text_content())
    except Exception:
        return metrics.norm_cell(fragment)


def lost_at(t, ok=0.8, lost=0.5):
    s0, s1, s2, s3 = (t[k] for k in STAGES)
    if s3["cellF1"] >= ok:
        return "ok"
    if s0["content"] < lost:
        return "not in the page HTML"
    if s0["cellF1"] < lost:
        return "not a <table> in the page (div grid etc.)"
    if s1["content"] < lost:
        return "model dropped it"
    if s1["cellF1"] < lost:
        return "model kept the text, broke the table"
    if s2["cellF1"] < lost:
        return "tidy unwrapped it (layout rule)"
    if s3["cellF1"] < lost:
        return "conversion broke it"
    return "partial (0.5-0.8 at the end)"


def main():
    ap = argparse.ArgumentParser(description="table extraction by pipeline stage")
    ap.add_argument("--worst", type=int, default=10)
    ap.add_argument("--json", help="write per-table results here")
    args = ap.parse_args()
    warnings.filterwarnings("ignore")
    import logging
    logging.disable(logging.WARNING)

    gt = ground_truth("wmb")
    runtime = HtmlRuntime()
    runtime.load()
    results = []
    for pid, url, html in pages("wmb"):
        refs = metrics.reference_tables(gt[pid]["markdown"])
        if not refs:
            continue
        base = page_base(html, url)
        sel = runtime.select_main_html(html, url)
        md = html_to_md(sel, base) if sel.strip() else ""
        tidy = tidy_main_html(sel, base) if sel.strip() else ""
        stage_out = {"S0_raw": (html_text(html), metrics.html_tables(html)),
                     "S1_model": (html_text(sel), metrics.html_tables(sel)),
                     "S2_tidy": (html_text(tidy), metrics.html_tables(tidy)),
                     "S3_md": (metrics.output_text(md), metrics.md_tables(md))}
        for i, ref in enumerate(refs):
            t: dict[str, Any] = {"id": pid, "url": url, "i": i, "cells": len(metrics.cells(ref))}
            t.update({k: metrics.table_score(ref, *v) for k, v in stage_out.items()})
            results.append(t)
    runtime.close()
    print(f"{len({t['id'] for t in results})} pages, {len(results)} reference tables\n")
    print(f"  {'stage':10} {'content':>8} {'cellF1':>8} {'rows':>8}   cellF1 weighted by cells")
    for k in STAGES:
        m = {x: sum(t[k][x] for t in results) / len(results) for x in ("content", "cellF1", "rows")}
        w = sum(t[k]["cellF1"] * t["cells"] for t in results) / sum(t["cells"] for t in results)
        print(f"  {k:10} {m['content']:8.3f} {m['cellF1']:8.3f} {m['rows']:8.3f}   {w:.3f}")
    print("\nwhere tables are lost (final cellF1 < 0.8):")
    for k, n in Counter(lost_at(t) for t in results).most_common():
        print(f"  {k:45} {n:4}")
    print(f"\nworst {args.worst} that survived tidy (S2 cellF1 >= 0.5):")
    bad = sorted((t for t in results if t["S2_tidy"]["cellF1"] >= 0.5), key=lambda t: t["S3_md"]["cellF1"])
    for t in bad[:args.worst]:
        print(f"  {t['id'][:14]} t{t['i']} {t['cells']:4} cells  S1 {t['S1_model']['cellF1']:.2f} S2 {t['S2_tidy']['cellF1']:.2f} "
              f"S3 {t['S3_md']['cellF1']:.2f}  {t['url'][:60]}")
    if args.json:
        with open(args.json, "w") as f:
            for t in results:
                f.write(json.dumps(t) + "\n")


if __name__ == "__main__":
    main()
