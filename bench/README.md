# Quality checks

Two layers, both run from the repository root:

| | What | Time | Needs |
|---|---|---|---|
| `src/sift_fetch/html/tests/`, `src/sift_fetch/pdf/tests/` | unit tests of the HTML → Markdown heuristics and PDF path, one case per bug found on a real page | < 1 s | no models |
| `bench/` | the full `extract()` on 1,098 real pages, scored against three reference datasets | ~2 min | models, datasets |

```sh
uv run --extra gpu --group test pytest            # unit tests
python bench/data/fetch.py                         # once: download the datasets (~180 MB, hash-checked)
uv run --extra gpu python bench/eval.py run        # the working tree -> bench/results/work.jsonl
uv run --extra gpu python bench/eval.py check      # exit 1 if a metric dropped below bench/baseline.json
```

## Before changing a heuristic

1. `bench/eval.py run` on the unchanged tree (or rely on `bench/baseline.json`).
2. Make the change, add a unit test for the case that motivated it.
3. `bench/eval.py against HEAD`: both versions on every page, with the pages that got better or worse.
   `bench/eval.py compare bench/results/work.jsonl bench/results/rev-HEAD.jsonl --show PAGE_ID` prints one
   page's Markdown diff.
4. Read the pages that got worse before deciding: a drop can be the reference disagreeing with a
   reasonable choice (WebMainBench keeps layout wrapper tables, WCXB counts comment threads as boilerplate).
5. When the change is in, `bench/eval.py run` and `bench/eval.py baseline` record the new numbers in
   `bench/baseline.json` (commit it with the change).

## Metrics (`bench/metrics.py`)

| Metric | Dataset | Meaning |
|---|---|---|
| `p` / `r` / `f1` | wmb, wcxb | words of the output against the reference (bags of words, Markdown reduced to text) |
| `with` / `without` | wcxb | share of must-have / must-not-have snippets in the output (`without`: lower is better) |
| `tables_cellF1` / `tables_rows` | wmb | each reference table against the best-matching output table: cell F1, share of rows found whole |
| `missing` | snap | must-contain phrases not in the output (lower is better) |

`check` fails when a metric is worse than the baseline by more than its tolerance (in `bench/eval.py`,
`CHECKED`; 0.002–0.005 for the means, 0 for `snap.missing`).

`sift_fetch.html.tables_bench` (`python -m sift_fetch.html.tables_bench`) is the diagnostic view of
tables: every reference table scored after each stage (page HTML, model selection, `tidy_main_html`,
Markdown) and the stage that loses it.

## PDF (`bench/pdf_eval.py`)

PDFs are measured on [olmOCR-bench](https://huggingface.co/datasets/allenai/olmOCR-bench)
(Allen AI, ODC-BY) with its official scorer: single PDF pages with pass/fail tests for text present
or absent, reading order, table cells and their neighbours, and formulas (compared as rendered by
KaTeX). `prepare` takes the first 40 PDFs of each of its 7 categories (formulas from arXiv, headers
and footers, small print, multi-column, old scans, old scans with math, tables): 276 pages, 1,613
tests, at a pinned commit.

```sh
python bench/pdf_eval.py prepare                             # once: ~60 MB -> bench/data/olmocr/
python bench/pdf_eval.py setup-scorer                        # once: olmocr[bench] + Chromium in bench/.olmocr-venv
uv run --extra gpu --extra pdf python bench/pdf_eval.py run  # auto + inspector; add mineru with --candidates
python bench/pdf_eval.py score                               # per candidate and category
python bench/pdf_eval.py check                               # auto against bench/pdf_baseline.json
```

`auto` is what the service serves (`sift_fetch.pdf.extract.extract_pdf`); `inspector` is the first stage
alone; `mineru` runs MinerU on every page, the ceiling of the second stage. MinerU stays warm in its
worker process (`sift_fetch/pdf/mineru_worker.py`) and takes ~3 s per single page on an M5 Max (7-8 s
when it started for every PDF), so a run with it takes ~15 minutes.
Without the `pdf` extra, `auto` is pdf-inspector alone.

`bench/pdf_modes.py` compares pdf-inspector's modes on one PDF (classification, plain text,
per-page Markdown, full Markdown, optional OCR), with characters/headings/tables/LaTeX markers and
timing.

The datasets themselves are described in [`data/README.md`](data/README.md).
