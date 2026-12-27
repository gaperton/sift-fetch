# sift-fetch

Fetches web pages and returns their main content as clean Markdown, for LLMs. Ships as a
[Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin for `web_extract`, and as an
HTTP service compatible with [Open WebUI](https://openwebui.com)'s external web loader.

Per URL:

1. **Plain HTTP first** (~0.1–1 s). Most pages, JSON and text need nothing more. PDFs go through
   [pdf-inspector](https://pypi.org/project/pdf-inspector/) first; with
   [MinerU](https://github.com/opendatalab/MinerU) installed, documents with formulas, damaged
   tables or no text layer (scans) get a second pass.
2. **Headless Chromium when needed**: heuristics catch JS app shells, consent walls, anti-bot
   interstitials, error pages and thin results. The browser waits for hydration, sits out
   challenges and strips overlays. A per-host memory learns where the browser helps and where it
   doesn't.
3. **Model-based main content**: [htmlsift](https://pypi.org/project/htmlsift/) selects it.
   [Pulpie](https://pypi.org/project/pulpie/) gets a try when htmlsift is unsure or keeps a tiny
   share of a big page, and its result is used when it is at least twice as long: Pulpie is the
   better model for front pages, listings and collections, htmlsift for articles, forums, products
   and tables.
4. **Repair what the model cut**: cells and rows pruned out of a data table it kept come back
   (Hacker News loses its rank, vote and comment cells otherwise), and teaser headlines get back
   their card links when the model dropped them (the Guardian's front page).
5. **Markdown**: [html-to-markdown](https://pypi.org/project/html-to-markdown/) renders the result
   after a tidy-up pass: forms, in-page TOCs, layout tables unwrapped, data tables flattened into
   plain grids (merged cells, nested tables), links around whole teaser cards moved to the
   headline, tracking parameters, image captions. Title, author, date, description, language and
   site name come from the page's markup.

No Docker, no queue, no database: one Python process. Quality is measured on 1,098 pages with
reference output (see [Development](#development)).

## Hermes Agent plugin

An extract-only web backend named `sift-fetch`; pair it with any search backend. macOS (Apple
silicon) and Linux; Windows is not supported yet.

```sh
hermes plugins install gaperton/sift-fetch --enable
hermes sift-fetch setup        # optional: download everything now instead of on first use
```

```yaml
# ~/.hermes/config.yaml
web:
  search_backend: searxng      # any search backend
  extract_backend: sift-fetch
```

### What it does on your machine

- **A local server process.** Extraction runs in a separate sift-fetch process, not inside Hermes.
  The plugin starts it on the first `web_extract`, bound to `127.0.0.1` with a random token. It is
  shared by all Hermes processes of a profile and exits by itself after `idle_minutes` without
  requests. `hermes sift-fetch status` shows it, `hermes sift-fetch stop` stops it.
- **Downloads on first use** (or on `hermes sift-fetch setup`), all from the official sources:
  - Python packages from PyPI, exactly as pinned in [`uv.lock`](uv.lock) with hashes, into a separate
    environment that Hermes's package manager builds (`~/.hermes/environments/sift-fetch`). With a
    GPU (NVIDIA, or Apple silicon) this includes torch: several GB on Linux with CUDA, less on macOS.
  - Model weights from Hugging Face, at pinned revisions: htmlsift, and on GPU machines Pulpie
    (`feyninc/pulpie-orange-small`, ~420 MB). They go to the standard Hugging Face cache
    (`~/.cache/huggingface`). Pulpie's model code comes from its Hugging Face repo at the pinned
    revision (`trust_remote_code`).
  - MinerU and its PDF models when `pdf_engine` is `auto` on a GPU or `mineru` (optional `pdf`
    extra). On Apple Silicon this is the `standard` tier with the native MLX VLM (`mlx-vlm`);
    first use downloads the models. PDFs then get LaTeX formulas and tables, with base64 page
    images always stripped. MinerU runs in its own worker process, started by the service on the
    first PDF that needs it and stopped after 5 minutes without one (`PDF_MINERU_IDLE`).
  - Chromium from Playwright's download servers, into Playwright's standard cache.

  Until setup finishes, `web_extract` fails fast and Hermes uses its fallback extractors. With
  `security.allow_lazy_installs: false`, nothing downloads until you run `hermes sift-fetch setup`.
- **Network**: the pages you extract, fetched directly from this machine (plain HTTP first, the
  headless browser when a page needs it). Private and loopback addresses are refused. No telemetry.
- **Files**: plugin state in `~/.hermes/plugin-data/sift-fetch/` (server state, logs, a per-host
  memory of where the browser helps).

### Settings

`hermes plugins config sift-fetch` (or the Desktop Plugins tab):

| Setting | Default | |
|---|---|---|
| `front_page_model` | `orange-small` | model for pages with no single main article (news front pages, listings): `orange-small`, `orange-base` or `off` |
| `accelerator` | `auto` | `auto`, `gpu` or `cpu` (small install without torch: htmlsift mini only, no Pulpie) |
| `pdf_engine` | `auto` | `auto` (pdf-inspector, plus MinerU on GPU machines for formulas, damaged tables and scans; documents over 50 pages stay on pdf-inspector), `inspector` (fast, no formulas), `mineru` (install and use MinerU even on CPU) |
| `idle_minutes` | `30` | stop the server after this long without requests |
| `service_url` | empty | use an existing sift-fetch server instead (API key from `SIFT_FETCH_API_KEY`) |

**`front_page_model` and licenses.** The default, `orange-small`, has weights under
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/): **non-commercial use only**. If you
use Hermes for work or in a product, set `front_page_model: orange-base` (Apache-2.0; same benchmark
score, about 3x slower: 4–5 s per front page on an M5 Max against 1.2–1.5 s) or `off`. Only front
pages and listings reach this model; articles, docs and posts are handled by htmlsift
(Apache-2.0).

Pulpie by [Feyn](https://huggingface.co/feyninc): [code](https://pypi.org/project/pulpie/)
(Apache-2.0), [orange-small](https://huggingface.co/feyninc/pulpie-orange-small) (CC BY-NC 4.0),
[orange-base](https://huggingface.co/feyninc/pulpie-orange-base) (Apache-2.0).
[htmlsift](https://pypi.org/project/htmlsift/): code and weights Apache-2.0. sift-fetch itself: [MIT](LICENSE).

**MinerU** (installed only with `pdf_engine: mineru`, or `auto` on a GPU machine) is Apache-2.0 with
additional terms: an organization with more than 100 million monthly active users or more than USD 20
million monthly revenue needs a separate commercial license from the MinerU team, and an online
service offered to third parties that is based on MinerU must say so in its interface or public
documentation. See the license shipped with the `mineru` package. pdf-inspector is MIT.

## Standalone service

### Install

Requires Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/).

```sh
git clone <repo> sift-fetch && cd sift-fetch
uv sync --extra gpu                   # htmlsift base + Pulpie on torch (GPU if present)
# or: uv sync                         # CPU only: htmlsift mini (int8 ONNX), no Pulpie
# add --extra pdf for MinerU (PDF formulas, damaged tables, scans; large download, see Licenses)
uv run playwright install --with-deps --no-shell chromium   # --with-deps needs sudo once
uv run sift-fetch                     # listens on 127.0.0.1:11237
```

Model weights download from Hugging Face on the first start.

Pulpie's own package metadata pins `transformers<5` and an old `selectolax`; `pyproject.toml`
overrides both (see the comment there), and `sift_fetch/html/models.py` restores the one transformers 4
function Pulpie's model code needs. Output is identical to transformers 4.

**Licenses**: htmlsift code and weights are Apache-2.0. Pulpie's code is Apache-2.0, but the
`pulpie-orange-small` weights are **CC BY-NC 4.0** (non-commercial). Set `FALLBACK=` (empty) or
install without the `gpu` extra to leave Pulpie out, or use `PULPIE_MODEL=orange-base` (Apache-2.0,
3x the parameters, same benchmark score). MinerU (`pdf` extra) has additional terms for very large
organizations and for online services; see [MinerU](#settings) above.

### macOS (Apple silicon)

The same install works; `--with-deps` is Linux-only and can be dropped. With the `gpu` extra both
models run on the Apple GPU (MPS), picked automatically. Pulpie runs there with SDPA attention in
fp16 (`PULPIE_MPS_FP16=false` for fp32). Measured on an M5 Max: htmlsift base 0.03–1.2 s per page,
Pulpie 0.4–1.7 s per front page. Do not run htmlsift base on the Mac's CPU (`HTMLSIFT_DEVICE=cpu`):
it takes minutes per page. For systemd, use a launchd agent instead.

### Reusing an existing torch install

torch with CUDA is several GB. To reuse one from another venv of the same Python version:

```sh
uv sync                                                   # without the gpu extra
uv pip install "transformers>=5" "selectolax>=0.4,<1" beautifulsoup4
uv pip install --no-deps "pulpie>=0.0.2"
echo /path/to/other/.venv/lib/python3.13/site-packages > .venv/lib/python3.13/site-packages/zz_torch.pth
```

`uv sync` removes packages it did not install, so run the service with `.venv/bin/sift-fetch`, not
`uv run`.

### systemd

[`deploy/sift-fetch.service`](deploy/sift-fetch.service) is a user unit; installation steps are in
the file.

### API

| Endpoint | |
|---|---|
| `POST /crawl` (also `/`, `/load`) | `{"urls": [...]}` → `[{"page_content": "markdown", "metadata": {...}}, ...]`, one per URL, in order. Failures: empty `page_content` and `metadata.error`. |
| `GET /fetch?url=...` | Markdown of one page as `text/plain` (debugging). |
| `GET /health` | `{"status": "ok", "htmlsift": "base", "pulpie": true}`; 503 when the browser is down. |

`metadata`: `source`, `final_url` (after redirects), `title`, `author`, `date`, `description`,
`language`, `sitename`, `extractor` (`htmlsift` / `pulpie` / `innertext` / `pdf-inspector` /
`pdf-inspector-ocr` / `pdf-inspector-text` / `mineru` / `raw`), `fetcher` (`http` / `browser` / `http-memory` /
`http-fallback`). PDFs also report `pdf_engine`, `pdf_type`, `page_count`, `pages_with_tables`,
`pages_with_columns`, `needs_ocr` and, after MinerU, `formulas`, `mineru_seconds` and `mineru_warm`
(false when this PDF started the MinerU worker).

**Open WebUI**: Admin Settings → Web Search → Loader → Web Loader Engine = `external`,
URL = `http://<host>:11237/crawl`, API key = the service's `API_KEY` (or empty).

To use a standalone service from Hermes, set the plugin's `service_url` setting to it.

### Configuration

Environment variables (see [`config.py`](src/sift_fetch/config.py) for all of them):

| Variable | Default | |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `11237` | bind address |
| `API_KEY` | empty | require `Authorization: Bearer <key>` |
| `CONCURRENCY` | `8` | pages rendered in the browser at once |
| `ALLOW_PRIVATE` | `false` | allow LAN/loopback targets (SSRF guard off) |
| `MAX_URLS` | `20` | URLs per `/crawl` request (more are dropped) |
| `URL_TIMEOUT` | `105` | seconds per URL, fetch and extraction together (room for a 50-page PDF through MinerU) |
| `HTMLSIFT_MODE` | `auto` | `base` (torch) / `mini` (ONNX, CPU) / `auto` (base when torch is installed) |
| `HTMLSIFT_DEVICE` / `PULPIE_DEVICE` | auto | `cuda` / `mps` / `cpu`; auto picks CUDA, then the Apple GPU |
| `FALLBACK` | `pulpie` | second model for pages htmlsift is unsure about (front pages, listings); empty = none |
| `PULPIE_MODEL` | `orange-small` | `orange-small` (CC BY-NC) or `orange-base` (Apache-2.0, ~3x slower) |
| `PULPIE_MPS_FP16` | `true` | Pulpie in fp16 on the Apple GPU (~2.7x faster than fp32) |
| `FAST_PATH` | `true` | try plain HTTP before the browser |
| `DOMAIN_MEMORY_FILE` | `~/.local/state/sift-fetch/domains.json` | per-host browser memory; empty = in memory only |
| `MAX_CHARS` | `0` | truncate Markdown (0 = never) |
| `IDLE_EXIT` | `0` | exit after this many seconds without requests (the Hermes plugin sets it); 0 = never |
| `PDF_ENGINE` | `auto` | `inspector` (pdf-inspector only), `mineru` (always), `auto` (MinerU for scans, with OCR; for text pdf-inspector's Markdown lost; for formulas; for tables it renders badly. Plain tables stay on pdf-inspector) |
| `PDF_INSPECTOR_OCR` | `false` | pdf-inspector's OCR mode; needs PDFium + ONNX Runtime, no formulas |
| `PDF_MINERU_TIER` | `standard` on Apple Silicon, `basic` elsewhere | MinerU tier: `basic` has formulas/tables without a VLM; `standard`/`advanced` add a VLM |
| `PDF_MINERU_VLM` | `mlx` on Apple Silicon, `auto` elsewhere | MinerU VLM engine: `mlx` (native `mlx-vlm`), `llama-cpp`, `vllm`, `auto` |
| `PDF_MINERU_OCR_MODE` | `txt` | MinerU OCR mode: `auto` / `txt` / `ocr` |
| `PDF_MAX_PAGES` | `0` | parse only the first N pages (0 = all) |
| `PDF_MINERU_MAX_PAGES` | `50` | documents longer than this never start MinerU in `auto`; they stay on pdf-inspector (0 = no limit). On an M5 Max, warm MinerU takes ~3 s for one page, ~11 s for a 15-page paper, ~85 s for 47 pages of dense math |
| `PDF_MINERU_IDLE` | `300` | seconds without a PDF before the MinerU worker exits and frees its models (0 = keep it while the service runs). Its first PDF after a start takes ~6 s longer (model loading) |
| `PDF_MINERU_WATCHDOG` | `10` | a MinerU parse gets 60 s plus this many seconds a page (300 s more when it starts the worker); past that the worker is killed and the PDF gets pdf-inspector's result. Guards against a MinerU deadlock (seen once); real parses take a fraction of it. 0 = off |

## Development

Unit tests (no models, under a second) and the extraction benchmark on 1,098 real pages with
reference outputs (~2 minutes): see [`bench/README.md`](bench/README.md). Current numbers are in
[`bench/baseline.json`](bench/baseline.json). [`AGENTS.md`](AGENTS.md) has the repository map, the
rules for changing a heuristic and what earlier changes taught (for people and coding agents).

```sh
uv run --extra gpu --group test pytest
uv run --extra gpu python bench/eval.py against HEAD
```

PDF: pdf-inspector is installed by default. MinerU (formulas + tables) is the optional `pdf`
extra; the first run downloads its models. On Apple Silicon the `pdf` extra includes MLX and the
default is `standard` + native `mlx-vlm`; elsewhere the default stays `basic`. Base64 images are
always stripped from the output.

```sh
uv sync --extra pdf
uv run python bench/pdf_modes.py paper.pdf          # compare pdf-inspector modes
uv run python bench/pdf_modes.py --ocr paper.pdf    # needs PDFium + ONNX Runtime
```

`PDF_ENGINE=mineru` forces MinerU for every PDF; `PDF_ENGINE=inspector` keeps the fast stage only.
In `auto`, documents over `PDF_MINERU_MAX_PAGES` (default 50) stay on pdf-inspector even if they
contain tables or formulas; only the explicit `PDF_ENGINE=mineru` bypasses that limit.
