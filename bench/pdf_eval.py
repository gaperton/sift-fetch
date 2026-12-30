"""PDF extraction on olmOCR-bench (allenai/olmOCR-bench, ODC-BY), scored by its official scorer.

    python bench/pdf_eval.py prepare [--per-category 40]   # tests + PDFs at a pinned commit -> bench/data/olmocr/
    python bench/pdf_eval.py setup-scorer                  # the official scorer in bench/.olmocr-venv
    uv run --extra gpu --extra pdf python bench/pdf_eval.py run [--candidates auto,inspector,mineru]
    python bench/pdf_eval.py score                         # -> bench/results/pdf-summary.json
    python bench/pdf_eval.py check | baseline              # against / into bench/pdf_baseline.json

olmOCR-bench is a set of single PDF pages with pass/fail tests: text present or absent, reading
order, table cells with their neighbours, and formulas (compared as rendered by KaTeX). Categories:
arxiv_math, headers_footers, long_tiny_text, multi_column, old_scans, old_scans_math, table_tests.
`prepare` takes the first N PDFs (by name) of each category, ~280 pages for N=40.

Candidates written by `run` (the working tree's sift_fetch.pdf):
    auto        PdfRuntime.extract with PDF_ENGINE=auto, what the service serves
    inspector   pdf-inspector's Markdown alone (the first stage)
    mineru      MinerU on every page (the second stage's ceiling; ~3 s a page, slow)
With both auto and mineru, MinerU runs once per page: auto's routing is the real one, its MinerU
answers come from the mineru run (with the OCR mode auto would use).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from typing import Any, cast

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(HERE, "data", "olmocr")
RESULTS = os.path.join(HERE, "results")
SUMMARY = os.path.join(RESULTS, "pdf-summary.json")
BASELINE = os.path.join(HERE, "pdf_baseline.json")
SCORER_VENV = os.path.join(HERE, ".olmocr-venv")
REPO = "allenai/olmOCR-bench"
REV = "54a96a6fb6a2bd3b297e59869491db4d3625b711"
CATEGORIES = ("arxiv_math", "headers_footers", "long_tiny_text", "multi_column", "old_scans",
              "old_scans_math", "table_tests")
TOLERANCE = 1.5  # percentage points, per category and overall, for `check`


def _get(path):
    url = f"https://huggingface.co/datasets/{REPO}/resolve/{REV}/bench_data/{path}"
    req = urllib.request.Request(url, headers={"User-Agent": "sift-fetch-bench/1"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"download failed: {url}")


def cmd_prepare(args):
    os.makedirs(DATA, exist_ok=True)
    total = 0
    for name in CATEGORIES:
        tests = [json.loads(line) for line in _get(f"{name}.jsonl").decode().splitlines() if line.strip()]
        pdfs = sorted({t["pdf"] for t in tests})[:args.per_category]
        keep = [t for t in tests if t["pdf"] in pdfs]
        with open(os.path.join(DATA, f"{name}.jsonl"), "w") as f:
            f.writelines(json.dumps(t) + "\n" for t in keep)
        for p in pdfs:
            dest = os.path.join(DATA, "pdfs", p)
            if not os.path.exists(dest):
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest + ".part", "wb") as f:
                    f.write(_get(f"pdfs/{p}"))
                os.replace(dest + ".part", dest)
        total += len(keep)
        print(f"{name}: {len(pdfs)} PDFs, {len(keep)} tests", flush=True)
    print(f"{total} tests in {DATA} (olmOCR-bench at {REV[:7]})")


def cmd_setup_scorer(args):
    py = os.path.join(SCORER_VENV, "bin", "python")
    subprocess.run(["uv", "venv", "-q", "--python", "3.12", SCORER_VENV], check=True)
    subprocess.run(["uv", "pip", "install", "-q", "--python", py, "olmocr[bench]>=0.4,<0.5", "numpy"], check=True)
    subprocess.run([py, "-m", "playwright", "install", "chromium"], check=True)  # KaTeX rendering of formulas
    print(f"scorer ready: {SCORER_VENV}")


def cmd_run(args):
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from sift_fetch.pdf import PdfRuntime, extract as pdf

    wanted = args.candidates.split(",")
    root = os.path.join(DATA, "pdfs")
    if not os.path.isdir(root):
        sys.exit("no PDFs: run `python bench/pdf_eval.py prepare` first")
    files = sorted(os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs if f.endswith(".pdf"))
    seconds = {c: 0.0 for c in wanted}
    routes = {}
    runtime = PdfRuntime()

    def write(cand, rel, md):
        out = os.path.join(DATA, cand, rel[:-4] + "_pg1_repeat1.md")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(md or "")

    def real_mineru(data: bytes, ocr_mode: str | None = None, pages: int | None = None) -> tuple[str, dict[str, Any]]:
        return pdf._mineru_extract(data, ocr_mode=ocr_mode, pages=pages, worker=runtime.worker)

    for i, rel in enumerate(files):
        data = open(os.path.join(root, rel), "rb").read()
        cache: dict[str, Any] = {}
        if "inspector" in wanted:
            t = time.monotonic()
            try:
                md, _ = pdf._inspector_extract(data)
            except Exception:
                md = ""
            seconds["inspector"] += time.monotonic() - t
            write("inspector", rel, md)
        if "mineru" in wanted:
            # the OCR mode auto would choose, so auto can reuse this answer
            md0, meta0 = ("", {})
            try:
                md0, meta0 = pdf._inspector_extract(data)
            except Exception:
                pass
            scan = meta0.get("needs_ocr") or (not md0.strip() and not pdf._text_layer(data))
            mode = "auto" if scan and pdf.PDF_MINERU_OCR_MODE == "txt" else pdf.PDF_MINERU_OCR_MODE
            t = time.monotonic()
            try:
                cache[mode] = real_mineru(data, ocr_mode=mode)
            except Exception as e:
                cache[mode] = e
                print(f"  mineru failed on {rel}: {str(e)[:160]}", flush=True)
            seconds["mineru"] += time.monotonic() - t
            write("mineru", rel, "" if isinstance(cache[mode], Exception) else cache[mode][0])
        if "auto" in wanted:
            def mineru(data, ocr_mode=None, pages=None, *, worker=None) -> tuple[str, dict[str, Any]]:
                hit = cache.get(ocr_mode or pdf.PDF_MINERU_OCR_MODE)
                if hit is None:
                    return real_mineru(data, ocr_mode=ocr_mode, pages=pages)
                if isinstance(hit, Exception):
                    raise hit
                return hit
            saved_mineru = pdf._mineru_extract
            pdf._mineru_extract = cast(Any, mineru)
            saved_engine = pdf.PDF_ENGINE
            pdf.PDF_ENGINE = "auto"
            t = time.monotonic()
            try:
                md, method, meta = runtime.extract(data, rel)
            finally:
                pdf._mineru_extract = saved_mineru
                pdf.PDF_ENGINE = saved_engine
            seconds["auto"] += time.monotonic() - t  # MinerU time only when not reused from the cache
            write("auto", rel, md)
            key = f"{rel.split('/')[0]}: {method}" + (f" ({meta['mineru_reason']})" if meta.get("mineru_reason") else "")
            routes[key] = routes.get(key, 0) + 1
        if (i + 1) % 20 == 0:
            print(f"  {i + 1}/{len(files)}", flush=True)
    runtime.close()
    print("seconds per page: " + ", ".join(f"{c} {s / len(files):.2f}" for c, s in seconds.items()))
    if routes:
        print("auto routing:")
        for k, n in sorted(routes.items()):
            print(f"  {k:48} {n}")


def cmd_score(args):
    py = os.path.join(SCORER_VENV, "bin", "python")
    if not os.path.exists(py):
        sys.exit("no scorer: run `python bench/pdf_eval.py setup-scorer` first")
    proc = subprocess.run([py, "-m", "olmocr.bench.benchmark", "--dir", DATA], capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    if proc.returncode != 0:
        sys.exit(out[-3000:])
    summary, cand = {}, None
    for line in out.splitlines():
        # A candidate the scorer could not score ("Average Score: FAILED") still starts a new block:
        # without this its per-file zeros overwrote the candidate printed before it.
        m = re.match(r"^(\S+)\s+: Average Score: (?:([\d.]+)%|FAILED)", line)
        if m:
            cand = m.group(1)
            summary[cand] = {"overall": float(m.group(2)) if m.group(2) else float("nan")}
            continue
        m = re.match(r"^\s+(\w+)\.jsonl\s+: ([\d.]+)%", line)
        if m and cand:
            summary[cand][m.group(1)] = float(m.group(2))
    os.makedirs(RESULTS, exist_ok=True)
    with open(SUMMARY, "w") as f:
        json.dump(summary, f, indent=1)
    cats = ["overall", *CATEGORIES]
    print(f"{'candidate':12}" + "".join(f"{c[:14]:>15}" for c in cats))
    for c, s in summary.items():
        print(f"{c:12}" + "".join(f"{s.get(k, float('nan')):15.1f}" for k in cats))
    print(f"\n(percent of tests passed; the official scorer's full report is in its output) -> {os.path.relpath(SUMMARY, ROOT)}")


def cmd_check(args):
    cur, base = json.load(open(SUMMARY))["auto"], json.load(open(BASELINE))["auto"]
    worse = [f"{k}: {base[k]} -> {cur.get(k)}" for k in base if cur.get(k, 0) < base[k] - TOLERANCE]
    for k in base:
        print(f"  {k:16} baseline {base[k]:5.1f}  now {cur.get(k, float('nan')):5.1f}")
    if worse:
        print("\nWORSE than the baseline:\n  " + "\n  ".join(worse))
        sys.exit(1)
    print(f"\nno category below the baseline by more than {TOLERANCE} points")


def cmd_baseline(args):
    summary = json.load(open(SUMMARY))
    rev = subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    with open(BASELINE, "w") as f:
        json.dump({"revision": rev, "date": time.strftime("%Y-%m-%d"), "olmocr_bench": REV,
                   "pages_per_category": 40, **summary}, f, indent=1)
        f.write("\n")
    print(f"written {os.path.relpath(BASELINE, ROOT)}")


def main():
    ap = argparse.ArgumentParser(description="PDF extraction on olmOCR-bench")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--per-category", type=int, default=40)
    sub.add_parser("setup-scorer")
    p = sub.add_parser("run")
    p.add_argument("--candidates", default="auto,inspector", help="any of auto, inspector, mineru")
    for name in ("score", "check", "baseline"):
        sub.add_parser(name)
    args = ap.parse_args()
    {"prepare": cmd_prepare, "setup-scorer": cmd_setup_scorer, "run": cmd_run, "score": cmd_score,
     "check": cmd_check, "baseline": cmd_baseline}[args.cmd](args)


if __name__ == "__main__":
    main()
