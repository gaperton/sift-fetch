"""Extraction quality on the regression datasets (bench/data): the full extract() as the pipeline calls
it (htmlsift, Pulpie fallback, Markdown conversion) on every page, scored against each reference.

    python bench/eval.py run                   # the working tree -> bench/results/work.jsonl + summary
    python bench/eval.py check                 # that run against bench/baseline.json; exit 1 on a drop
    python bench/eval.py against HEAD          # also run a git revision; per-page differences
    python bench/eval.py compare A.jsonl B.jsonl [--show PAGE_ID] [--worst N]
    python bench/eval.py baseline              # the last working-tree run becomes bench/baseline.json

    options for run/against: --datasets snap,wcxb,wmb  --limit N (pages per dataset)

Run from the repository root in the project environment: uv run --extra gpu python bench/eval.py ...
(the models load once per run, ~20 s; a full run of the three datasets takes ~2 min on an M5 Max).
Datasets: python bench/data/fetch.py downloads wcxb and wmb (snap is in the repository).

Metrics (bench/metrics.py):
    wmb   p / r / f1          words of the output against the reference Markdown
          tables_cellF1/rows  every reference table against the best-matching output table
    wcxb  p / r / f1          against the reference main-content text
          with / without      share of must-have / must-not-have snippets present (without: lower is better)
    snap  missing             must-contain phrases not in the output (lower is better)
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import warnings
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.join(HERE, "results")
BASELINE = os.path.join(HERE, "baseline.json")
DATASETS = ("snap", "wcxb", "wmb")
# metric -> (direction, tolerance for `check`); +1 higher is better, -1 lower is better
CHECKED = {
    "wmb.f1": (1, 0.002), "wmb.p": (1, 0.003), "wmb.r": (1, 0.003),
    "wmb.tables_cellF1": (1, 0.005), "wmb.tables_rows": (1, 0.005),
    "wcxb.f1": (1, 0.002), "wcxb.p": (1, 0.003), "wcxb.r": (1, 0.003),
    "wcxb.with": (1, 0.003), "wcxb.without": (-1, 0.003),
    "snap.missing": (-1, 0),
}

sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "data"))
import metrics  # noqa: E402
from loaders import ground_truth, pages  # noqa: E402


# ---------------------------------------------------------------- running
def run(out_path, datasets, limit, src=None):
    """Extract every page with the sift_fetch package in src (default: the working tree) and write
    one JSON record per page."""
    if src:
        sys.path.insert(0, src)
    warnings.filterwarnings("ignore")
    import sift_fetch
    import logging
    logging.disable(logging.WARNING)
    from sift_fetch.html import HtmlRuntime

    print(f"  sift_fetch from {os.path.relpath(os.path.dirname(sift_fetch.__file__), ROOT)}", flush=True)
    html_runtime = HtmlRuntime()
    html_runtime.load()
    t0 = time.monotonic()
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as out:
        for ds in datasets:
            gt = ground_truth(ds)
            n = 0
            for pid, url, html in pages(ds):
                if limit and n >= limit:
                    break
                t = time.monotonic()
                md, method, _ = html_runtime.extract(html, url)
                rec = {"ds": ds, "id": pid, "url": url, "method": method, "len": len(md),
                       "s": round(time.monotonic() - t, 3), "md": md}
                rec.update(score(ds, md, gt[pid]))
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n += 1
            print(f"  {ds}: {n} pages ({time.monotonic() - t0:.0f} s)", flush=True)
    html_runtime.close()


def score(ds, md, ref):
    if ds == "wmb":
        p, r, f1 = metrics.prf(md, ref["markdown"])
        refs = metrics.reference_tables(ref["markdown"])
        out_text, out_tables = metrics.output_text(md), metrics.md_tables(md)
        tables = [s for s in (metrics.table_score(t, out_text, out_tables) for t in refs) if s]
        return {"p": p, "r": r, "f1": f1, "tables": [{**s, "cells": len(metrics.cells(t))}
                                                    for s, t in zip(tables, refs)]}
    if ds == "wcxb":
        p, r, f1 = metrics.prf(md, ref["text"])
        pm = metrics.plain(md)
        return {"p": p, "r": r, "f1": f1, "with": metrics.snippet_share(pm, ref["with"]),
                "without": metrics.snippet_share(pm, ref["without"])}
    low = md.lower()
    return {"missing": sum(1 for m in ref["must"] if m.lower() not in low), "must": len(ref["must"])}


# ---------------------------------------------------------------- summaries
def load(path):
    with open(path) as f:
        return [json.loads(line) for line in f]


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def summary(recs):
    s = {}
    for ds in DATASETS:
        rs = [r for r in recs if r["ds"] == ds]
        if not rs:
            continue
        d: dict[str, Any] = {"pages": len(rs), "seconds": round(sum(r["s"] for r in rs), 1)}
        if ds == "snap":
            d["missing"] = sum(r["missing"] for r in rs)
        else:
            for k in ("p", "r", "f1") + (("with", "without") if ds == "wcxb" else ()):
                d[k] = _mean(r[k] for r in rs)
        if ds == "wmb":
            ts = [t for r in rs for t in r["tables"]]
            d["tables"] = len(ts)
            d["tables_cellF1"] = _mean(t["cellF1"] for t in ts)
            d["tables_rows"] = _mean(t["rows"] for t in ts)
        s[ds] = d
    return s


def flat(s):
    return {f"{ds}.{k}": v for ds, d in s.items() for k, v in d.items()}


def print_summary(s, other=None, labels=("run", "")):
    a, b = flat(s), flat(other) if other else {}
    print(f"  {'metric':22} {labels[0]:>10}" + (f" {labels[1]:>10}   delta" if other else ""))
    for k in a:
        if other and k in b and isinstance(a[k], (int, float)) and isinstance(b[k], (int, float)):
            d = a[k] - b[k]
            print(f"  {k:22} {a[k]:>10} {b[k]:>10}   {d:+.4f}" if d else f"  {k:22} {a[k]:>10} {b[k]:>10}")
        else:
            print(f"  {k:22} {a[k]!s:>10}")


# ---------------------------------------------------------------- commands
def cmd_run(args):
    datasets = args.datasets.split(",")
    out = os.path.join(RESULTS, f"{args.label}.jsonl")
    print(f"running {'the working tree' if not args.src else args.src} on {', '.join(datasets)}")
    run(out, datasets, args.limit, args.src)
    print(f"results: {os.path.relpath(out, ROOT)}")
    s = summary(load(out))
    base = json.load(open(BASELINE))["summary"] if os.path.exists(BASELINE) else None
    print_summary(s, base, ("this run", "baseline")) if base else print_summary(s)


def cmd_against(args):
    """Run a git revision's sift_fetch (extracted with git archive into a temp dir, in its own
    process) and the working tree, then compare."""
    tmp = tempfile.mkdtemp(prefix="sift-bench-")
    try:
        archive = subprocess.run(["git", "-C", ROOT, "archive", args.rev, "src"], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", tmp], input=archive, check=True)
        common = ["--datasets", args.datasets] + (["--limit", str(args.limit)] if args.limit else [])
        rev_label = "rev-" + args.rev.replace("/", "_")
        print(f"== {args.rev}")
        subprocess.run([sys.executable, __file__, "run", "--src", os.path.join(tmp, "src"), "--label", rev_label,
                        "--quiet", *common], check=True)
        print("== working tree")
        subprocess.run([sys.executable, __file__, "run", "--label", "work", "--quiet", *common], check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    compare(os.path.join(RESULTS, "work.jsonl"), os.path.join(RESULTS, f"{rev_label}.jsonl"),
            ("work", args.rev), args.worst, None)


def compare(path_a, path_b, labels, worst, show):
    a, b = load(path_a), load(path_b)
    ib = {(r["ds"], r["id"]): r for r in b}
    print_summary(summary(a), summary(b), labels)
    for ds in DATASETS:
        pairs = [(r, ib[(r["ds"], r["id"])]) for r in a if r["ds"] == ds and (r["ds"], r["id"]) in ib]
        if not pairs:
            continue
        changed = [(x, y) for x, y in pairs if x["md"] != y["md"]]
        key, sign = ("missing", -1) if ds == "snap" else ("f1", 1)
        moved = sorted(((sign * (x[key] - y[key]), x, y) for x, y in changed), key=lambda t: t[0])
        worse = [m for m in moved if m[0] < -0.005]
        better = [m for m in moved if m[0] > 0.005]
        print(f"\n{ds}: output differs on {len(changed)} of {len(pairs)} pages; {key} better on {len(better)}, "
              f"worse on {len(worse)} (by more than 0.005)")
        for d, x, y in worse[:worst]:
            print(f"   worse  {d:+.3f}  {x['id'][:14]:14} {y['method']}->{x['method']} len {y['len']}->{x['len']}  {x['url'][:70]}")
        for d, x, y in better[::-1][:worst]:
            print(f"   better {d:+.3f}  {x['id'][:14]:14} {y['method']}->{x['method']} len {y['len']}->{x['len']}  {x['url'][:70]}")
    if show:
        import difflib
        for r in a:
            if r["id"].startswith(show):
                o = ib[(r["ds"], r["id"])]
                print(f"\n===== {r['ds']} {r['id']} {r['url']}")
                for line in difflib.unified_diff(o["md"].splitlines(), r["md"].splitlines(), labels[1], labels[0], lineterm="", n=1):
                    print(line[:200])


def cmd_compare(args):
    compare(args.a, args.b, (os.path.basename(args.a), os.path.basename(args.b)), args.worst, args.show)


def cmd_check(args):
    s = summary(load(args.results))
    base = json.load(open(BASELINE))["summary"]
    cur, ref = flat(s), flat(base)
    print_summary(s, base, ("this run", "baseline"))
    failed = []
    for k, (direction, tol) in CHECKED.items():
        if k in cur and k in ref and cur[k] is not None and ref[k] is not None:
            if direction * (cur[k] - ref[k]) < -tol - 1e-9:
                failed.append(f"{k}: {ref[k]} -> {cur[k]} (tolerance {tol})")
    if failed:
        print("\nWORSE than the baseline:\n  " + "\n  ".join(failed))
        sys.exit(1)
    print("\nno metric below the baseline tolerance")


def cmd_baseline(args):
    s = summary(load(args.results))
    rev = subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "-C", ROOT, "status", "--porcelain", "src"], capture_output=True, text=True).stdout.strip())
    with open(BASELINE, "w") as f:
        json.dump({"revision": rev + ("+changes" if dirty else ""), "date": time.strftime("%Y-%m-%d"),
                   "summary": s, "checked": {k: {"direction": d, "tolerance": t} for k, (d, t) in CHECKED.items()}},
                  f, indent=1)
        f.write("\n")
    print(f"baseline written: {os.path.relpath(BASELINE, ROOT)} ({rev}{'+changes' if dirty else ''})")
    print_summary(s)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "against"):
        p = sub.add_parser(name)
        if name == "against":
            p.add_argument("rev")
            p.add_argument("--worst", type=int, default=8)
        else:
            p.add_argument("--src", help="directory holding the sift_fetch package to run (default: the working tree)")
            p.add_argument("--label", default="work", help="results file name (bench/results/LABEL.jsonl)")
            p.add_argument("--quiet", action="store_true", help=argparse.SUPPRESS)
        p.add_argument("--datasets", default=",".join(DATASETS))
        p.add_argument("--limit", type=int, default=0)
    p = sub.add_parser("compare")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--worst", type=int, default=8)
    p.add_argument("--show", help="print the diff of the page whose id starts with this")
    for name in ("check", "baseline"):
        p = sub.add_parser(name)
        p.add_argument("results", nargs="?", default=os.path.join(RESULTS, "work.jsonl"))
    args = ap.parse_args()
    if args.cmd == "run" and args.quiet:
        datasets = args.datasets.split(",")
        run(os.path.join(RESULTS, f"{args.label}.jsonl"), datasets, args.limit, args.src)
        return
    {"run": cmd_run, "against": cmd_against, "compare": cmd_compare, "check": cmd_check,
     "baseline": cmd_baseline}[args.cmd](args)


if __name__ == "__main__":
    main()
