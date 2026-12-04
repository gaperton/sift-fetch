# Changelog

## 0.3.1 — 2026-12-04

### PDFs: MinerU stays loaded

MinerU now runs in its own long-lived worker process instead of starting for every PDF. Its
models stay loaded between PDFs. Same output, same olmOCR-bench score (75.2%), 2.4x faster on
an M5 Max:

| olmOCR-bench, 276 pages | 0.3.0 | 0.3.1 |
|---|---|---|
| median, pages that go to MinerU | 7.3 s | 2.8 s |
| p90, all pages | 9.7 s | 5.2 s |
| whole run | 25 min | 11 min |

- The worker exits after 5 minutes without a PDF and frees its memory (`PDF_MINERU_IDLE`). The
  first PDF after that takes about 6 s longer.
- A MinerU crash no longer touches web pages: the PDF gets the first stage's result and the
  next PDF starts a new worker.
- **Watchdog.** MinerU once deadlocked on a page it normally parses in 3 s, and every later PDF
  waited behind it. A parse now gets 60 s plus 10 s a page (`PDF_MINERU_WATCHDOG`), and 300 s
  more when it starts the worker (model loading, and the download on first use). Past that the
  worker is killed and the PDF gets the first stage's result. Real parses take a fraction of
  that: 47 pages of dense math take about 85 s.
- **The cause of that deadlock** is a race in model loading, not in MinerU: transformers reads
  weights from 4 threads, and safetensors can deadlock between its lazy initialisation and
  Python's GIL. Weights now load in one thread (`HF_DEACTIVATE_ASYNC_LOAD=1`, set by default for
  the service and the worker). Loading takes as long as before. The same race could hang the
  service at start, while loading htmlsift and Pulpie.
- Metadata: `mineru_warm` (false when this PDF started the worker), `mineru_pages`.

### Web pages

- One-row tables with an image-only cell are layout, not data: a page of 50 episode cards
  (wvinbath.com) came out as 50 one-row Markdown tables.

### When you update

```sh
hermes plugins update sift-fetch
```

The version is in `pyproject.toml`, so the plugin runs its setup once more on first use. The
dependencies did not change: nothing new is downloaded.

## 0.3.0 — 2026-12-02

### PDFs: real parsing instead of plain text

0.2.0 read a PDF's text layer with pypdf. PDFs now go through two stages:

- **pdf-inspector** (MIT, always installed) reads the text layer in reading order and turns
  tables into Markdown. If its Markdown lost most of the text (small print), the plain text
  layer is served instead.
- **MinerU** runs when the first stage needs help: scans (with OCR), formulas (as LaTeX),
  tables the first stage renders badly, text it lost. Plain tables stay on pdf-inspector.
  Documents over 50 pages always stay on pdf-inspector. If MinerU fails, you get the first
  stage's result.

On [olmOCR-bench](https://huggingface.co/datasets/allenai/olmOCR-bench) (276 pages, 1,613
tests), `auto` passes 75.2% of tests (0.2.0: 29.8%). pdf-inspector alone passes 28.5%; MinerU on every page
passes 79.8%. Measured on Apple Silicon with MinerU's standard tier.

New setting **`pdf_engine`**:

| Value | What it does |
|---|---|
| `auto` (default) | MinerU on GPU machines, pdf-inspector only on CPU |
| `inspector` | the fast stage only, no formulas |
| `mineru` | installs MinerU even without a GPU |

On Apple Silicon, MinerU runs its standard tier with a vision-language model on MLX: about
5 s to start, then about 1 s a page (up to 1.7 s with dense math) on an M5 Max. Other GPUs
use the basic tier.

### Web pages

- **Tables.** Cells and rows the model dropped from a data table it kept are restored. Nested
  layout tables are split apart. Data tables get a header row and a plain grid, so merged
  cells and `rowspan` no longer turn them into bullet lists or lose cells.
- **Front pages and listings.** Headlines that are whole-card links come out as headings with
  their link. Tables of contents are dropped.
- **Model routing.** The front-page model (Pulpie) now runs when htmlsift is unsure (its
  best block below 0.9 probability) or found under 5% of a large page. Its result is used
  only when at least twice as long. These thresholds were measured on 1,098 pages with
  reference outputs: always taking the longer result let page chrome into ordinary articles.

### When you update

```sh
hermes plugins update sift-fetch
```

- The dependencies changed, so the plugin sets itself up again on first use (or run
  `hermes sift-fetch setup`).
- On a GPU machine with `pdf_engine: auto`, this installs MinerU and its PDF models, a large
  download. To skip it, set `pdf_engine: inspector` first (`hermes plugins config sift-fetch`).
- **MinerU license:** Apache-2.0 with extra terms. Products above 100 million monthly active
  users or USD 20 million monthly revenue need a commercial license from the MinerU team.
  Online services offered to third parties must credit MinerU. See [README.md](README.md#settings).
- The per-URL time limit is now 105 s (was 60 s), to leave room for a long PDF through MinerU.

### For developers

- `uv sync --extra pdf` installs MinerU. pypdf is no longer a dependency.
- New `tests/` (unit, no models, under a second) and `bench/`:
  - `bench/eval.py`: the full pipeline on 1,098 pages against WebMainBench, WCXB and saved
    snapshots, with a committed baseline.
  - `bench/pdf_eval.py`: PDFs on olmOCR-bench with the official scorer.
- Test pages live in [gaperton/sift-fetch-tests](https://github.com/gaperton/sift-fetch-tests),
  downloaded with SHA-256 checks.
- [AGENTS.md](AGENTS.md): repository map, how to change a heuristic, what earlier measurements
  settled.
- New environment variables: `PDF_ENGINE`, `PDF_MINERU_MAX_PAGES`, `PDF_MINERU_TIER`,
  `PDF_MINERU_VLM`, `PDF_MINERU_OCR_MODE`, `PDF_MAX_PAGES`, `PDF_INSPECTOR_OCR`.

## 0.2.0

Hermes Agent plugin: the repository root is the plugin. It installs and starts the service
itself. Apple Silicon GPU support.
