# AGENTS.md

Guidance for people and coding agents working in this repository. User-facing documentation is in
[README.md](README.md); the quality tooling in [bench/README.md](bench/README.md).

## What this is

sift-fetch turns web pages and PDFs into main-content Markdown for LLMs. One codebase, two products:

- **A standalone HTTP service** (`src/sift_fetch`, `uv run sift-fetch`), Open WebUI-compatible (`POST /crawl`).
- **A Hermes Agent plugin.** The repository root *is* the plugin (`plugin.yaml`, `__init__.py`,
  `hermes_plugin/`): Hermes clones it, builds the service's Python environment from this
  `pyproject.toml` + `uv.lock` (`python_runtime: external`), and the plugin starts the service as a
  local process (`hermes_plugin/sidecar.py`).

## Map

| Path | What |
|---|---|
| `src/sift_fetch/runtime.py` | `Runtime`: owns `HtmlRuntime`, `HttpRuntime`, `PdfRuntime`, and `DomainMemory`; `async with` lifecycle used by the server |
| `src/sift_fetch/pipeline.py` | per URL: raw HTTP fetch, extraction, Markdown heuristics, memory, forced browser escalation, Open WebUI document mapping |
| `src/sift_fetch/content.py` | raw body dispatch by content type (HTML, PDF, text/JSON/XML), response charset decoding and HTML sniffing |
| `src/sift_fetch/extractor.py` | stateful `Extractor[T]` protocol (`load`/`extract`/`close`) and `Extraction` result tuple shared by `HtmlRuntime` and `PdfRuntime` |
| `src/sift_fetch/heuristics.py` | Markdown-dependent browser-escalation checks after extraction (`prose_len`, too little text, script junk) |
| `src/sift_fetch/memory.py` | per-host memory of whether the browser helped, persisted to JSON |
| `src/sift_fetch/http/` | HTTP fetching and raw-HTML browser escalation: `runtime.py` (`HttpRuntime`), `service.py` (`Fetched`), `browser.py` (Playwright Chromium and `BrowserManager`), `fetch.py` (`HttpClient`), `heuristics.py` (raw HTML checks), `antibot.py`, `ssrf.py` |
| `src/sift_fetch/html/models.py` | htmlsift and Pulpie: loading, device choice (CUDA / MPS / CPU), Pulpie's loader and pinned revisions |
| `src/sift_fetch/html/runtime.py` | `HtmlRuntime`: owns the models and the extraction cascade (`load`, `close`, `extract`, `select_main_html`) |
| `src/sift_fetch/html/extract.py` | model routing (`found_nothing`, `FALLBACK_*`), `tidy_main_html`, Markdown conversion, page metadata |
| `src/sift_fetch/html/restore.py` | cells/rows htmlsift pruned out of a data table it kept come back |
| `src/sift_fetch/html/tables.py` | layout vs data table rules, shared by extract.py and restore.py |
| `src/sift_fetch/pdf/` | Markdown extraction from PDFs: `runtime.py` (`PdfRuntime`, owns the MinerU `Worker`), `extract.py` (pdf-inspector, its text layer as a check, MinerU helpers with `PDF_ENGINE=auto` routing, 50-page cap), `mineru_worker.py` (long-lived worker process, warm models, idle exit, watchdog that kills a hung parse) |
| `src/sift_fetch/server.py`, `config.py` | FastAPI app, settings (environment variables) |
| `hermes_plugin/` | the web_extract provider, the managed server (setup, start, idle stop), `hermes sift-fetch` CLI |
| `tests/` | unit tests, no models or network, a few seconds |
| `bench/` | full-pipeline benchmark on 1,098 pages with references (`eval.py`); PDFs on olmOCR-bench (`pdf_eval.py`) |

## Commands

```sh
uv sync --extra gpu [--extra pdf]                      # dev environment (pdf = MinerU, large)
uv run playwright install --no-shell chromium          # once, for the browser path (--with-deps needs sudo on Linux)
uv run --extra gpu --group test pytest                 # unit tests (add a test path or -k to focus)
python bench/data/fetch.py                             # once: datasets (~180 MB, hash-checked, git-ignored)
python bench/pdf_eval.py prepare                       # once: olmOCR-bench PDFs (~60 MB, git-ignored)
python bench/pdf_eval.py setup-scorer                  # once: official scorer + Chromium in bench/.olmocr-venv
uv run --extra gpu python bench/eval.py against HEAD   # your tree vs the last commit, every page
uv run --extra gpu python bench/eval.py check          # exit 1 below bench/baseline.json
uv run --extra gpu python -m sift_fetch.html.tables_bench # where tables get lost, by stage
uv run --extra gpu --extra pdf python bench/pdf_eval.py run [--candidates auto,inspector,mineru]
python bench/pdf_eval.py score                         # or `check` against bench/pdf_baseline.json
hermes plugins validate .                              # what the Hermes catalog CI runs
```

`hermes plugins validate .` scans every file in the directory, git-ignored ones too: `.venv`,
`bench/.olmocr-venv` and the datasets fail its security scan locally. Run it on a clean copy
(`git ls-files -co --exclude-standard`, or a fresh clone), as the catalog CI does.

Keep the `--extra`/`--group` flags the same between `uv` commands, or `uv` re-syncs the environment.

## Changing extraction behaviour

Every heuristic here was tuned on a page someone looked at, and several looked right on that page
and were wrong on the next thousand. The rule:

1. Reduce the problem to a minimal HTML case and add a failing unit test to `tests/sift_fetch/html/`.
2. Fix it.
3. `bench/eval.py against HEAD`. Read the pages that got worse, not only the averages.
4. Decide with the reference conventions in mind (below), then `bench/eval.py run` +
   `bench/eval.py baseline` and commit `bench/baseline.json` with the change.

Iterate cheaply with `bench/eval.py run --datasets snap,wcxb,wmb --limit N`; `bench/eval.py compare
A.jsonl B.jsonl --show PAGE_ID` prints one page's Markdown diff.

Reference conventions differ, and that is part of reading results:

- **WebMainBench (`wmb`)** counts teaser lists as boilerplate and keeps layout wrapper tables as
  tables. htmlsift was trained on it, so it flatters htmlsift.
- **WCXB (`wcxb`)** counts listings and collections as content (what an agent wants from a front
  page) and comment threads as boilerplate. It is the fairer judge between the two models.
- **`snap`** (42 saved pages) has must-contain phrases only. Static HTML: pages that render their
  content with JavaScript (Bloomberg, TechCrunch and CNN front pages) are empty here; the browser
  path, which handles them live, is not covered by the benchmark.

## What earlier measurements settled

Check these before re-trying an idea; the numbers are on the 1,098 benchmark pages.

- **Model routing** (`extract.FALLBACK_BELOW_PROB = 0.9`, `FALLBACK_MIN_GAIN = 2.0`): Pulpie is
  tried when htmlsift's most likely block is below 0.9 or its result is under 5% of a big page, and
  used only when twice as long. Taking the longer of both models' results on every page scores
  higher on WCXB but lets Pulpie's page chrome into ordinary articles (F1 -0.3 to -0.85 on those).
- **html-to-markdown with our options** is as good as markdownify and MarkItDown after our tidy-up
  and 5-9x faster; turndown, pandoc and the Go html-to-markdown are worse on our pages (tables in
  particular). Its defaults drop `<nav>`/`<header>`/`<form>` with their content: keep
  `H2M_OPTIONS`.
- **Rendering data tables ourselves** instead of html-to-markdown was tried and reverted: tables
  cellF1 0.727 against 0.742, and ~60 more lines. The table workarounds in `flatten_data_table`
  and `separate_tables` are covered by `tests/sift_fetch/html/tables.py`.
- **restore.py restores data tables only.** Restoring cells of layout tables brought back menus and
  ads (money.cnn.com, china.org.cn); restoring list items brought back comment threads and
  mega-menus and cost precision on both references.
- **restore_card_links** only uses a link whose `aria-label` or text matches the headline, in a
  container of at most 12 links. Unlabelled links are share buttons as often as card overlays;
  `title=` holds Wikipedia's "Edit section: ..." labels.
- **Weights load in one thread** (`HF_DEACTIVATE_ASYNC_LOAD=1`, config.py). transformers' 4-thread
  loading deadlocked a MinerU process in safetensors (OnceLock vs GIL); one thread loads htmlsift
  and Pulpie just as fast (24.1 s vs 24.2 s).
- **Apple GPU**: htmlsift base on the Mac's CPU takes minutes per page (MPS is chosen
  automatically); Pulpie on MPS runs SDPA attention in fp16 (2.4x and 2.7x faster than eager fp32).

## lxml and html-to-markdown traps

- An lxml element without children is **falsy**: never `next(...) or default` with elements; test
  `is None`.
- `lxml.html.fromstring(fragment)` roots the fragment in an implied `<html><body>`:
  `el.getroottree().getroot()` is not your fragment's top element.
- A lone `<table>` fragment parses with the table as the root (no parent to replace it in).
- html-to-markdown renders a table as a bullet list when it has `border="0"` and merged cells, many
  links and no `<th>`, or a nested table; with `rowspan` it drops the row's last cell. That is why
  data tables get a `<th>` first row, plain grids and no nested tables before conversion.

## Hermes plugin catalog constraints

The plugin is meant for the public Hermes catalog; its admission rules apply to everything in the
repository (`hermes plugins validate .` checks most of them):

- **No self-updating code**: nothing the plugin runs may come from outside the reviewed commit,
  except dependencies pinned in `uv.lock` and model weights at pinned revisions. Pulpie runs model
  code from its Hugging Face repo, so `models.PULPIE_REVISIONS` pins commits; bump one only after
  reading that commit.
- **Upper bounds on every dependency** in `pyproject.toml`; resolve the lock with care.
- **Test tools in the `test` dependency group, not `dev`** (uv installs `dev` by default, and the
  plugin's environment must not get it).
- **No third-party pages in the repository**: the install scanner reads every file (a saved GitHub
  page mentioning `.claude/` failed it as dangerous) and the plugin tree must stay small. Test pages
  live in [gaperton/sift-fetch-tests](https://github.com/gaperton/sift-fetch-tests) and are
  downloaded by `bench/data/fetch.py` with SHA-256 checks.
- **Secrets** through `agent.secret_scope.get_secret`, plugin state in `plugin_data_dir()`, no
  prompts that would hang unattended runs (the sidecar fails fast with a message instead).
- **Disclose** in README.md what runs and downloads on the user's machine and under which licenses
  (`orange-small` is CC BY-NC; MinerU has extra terms).
- Changing `pyproject.toml`, `uv.lock`, or a plugin setting that changes `server_env()` makes
  every installed plugin re-run its setup (`sidecar.Settings.fingerprint`).

## Conventions

- Comments and docstrings explain *why* (often with the page or number that motivated a rule),
  not what the next line does.
- Constants that were tuned carry the measurement that set them.
- Benchmark results (`bench/results/`) and datasets (`bench/data/wcxb`, `wmb`, `snapshots`,
  `olmocr`) are git-ignored; only `bench/baseline.json` and `bench/pdf_baseline.json` are committed.
