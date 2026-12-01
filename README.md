# sift-fetch

Fetches web pages and returns their main content as clean Markdown, for LLMs. Ships as an HTTP
service compatible with [Open WebUI](https://openwebui.com)'s external web loader, plus a
[Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that uses the same service for
`web_extract`.

Per URL:

1. **Plain HTTP first** (~0.1–1 s). Most pages, PDFs, JSON and text need nothing more.
2. **Headless Chromium when needed**: heuristics catch JS app shells, consent walls, anti-bot
   interstitials, error pages and thin results. The browser waits for hydration, sits out
   challenges and strips overlays. A per-host memory learns where the browser helps and where it
   doesn't.
3. **Model-based extraction**: [htmlsift](https://pypi.org/project/htmlsift/) selects the main
   content; when it finds none (news front pages, listings), [Pulpie](https://pypi.org/project/pulpie/)
   gets a try. [html-to-markdown](https://pypi.org/project/html-to-markdown/) renders the result
   after a tidy-up pass (forms, layout tables, in-page TOCs, tracking parameters, image captions).
   Title, author, date, description, language and site name come from the page's markup.

No Docker, no queue, no database: one Python process.

## Install

Requires Python ≥ 3.12 and [uv](https://docs.astral.sh/uv/).

```sh
git clone <repo> sift-fetch && cd sift-fetch
uv sync --extra gpu                   # htmlsift base + Pulpie on torch (GPU if present)
# or: uv sync                         # CPU only: htmlsift mini (int8 ONNX), no Pulpie
uv run playwright install --with-deps --no-shell chromium   # --with-deps needs sudo once
uv run sift-fetch                     # listens on 127.0.0.1:11237
```

Model weights download from Hugging Face on the first start.

Pulpie's own package metadata pins `transformers<5` and an old `selectolax`; `pyproject.toml`
overrides both (see the comment there), and `sift_fetch/models.py` restores the one transformers 4
function Pulpie's model code needs. Output is identical to transformers 4.

**Licenses**: htmlsift code and weights are Apache-2.0. Pulpie's code is Apache-2.0, but the
`pulpie-orange-small` weights are **CC BY-NC 4.0** (non-commercial). Set `FALLBACK=` (empty) or
install without the `gpu` extra to leave Pulpie out, or use `PULPIE_MODEL=orange-base` (Apache-2.0,
3x the parameters, same benchmark score).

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

## API

| Endpoint | |
|---|---|
| `POST /crawl` (also `/`, `/load`) | `{"urls": [...]}` → `[{"page_content": "markdown", "metadata": {...}}, ...]`, one per URL, in order. Failures: empty `page_content` and `metadata.error`. |
| `GET /fetch?url=...` | Markdown of one page as `text/plain` (debugging). |
| `GET /health` | `{"status": "ok", "htmlsift": "base", "pulpie": true}`; 503 when the browser is down. |

`metadata`: `source`, `final_url` (after redirects), `title`, `author`, `date`, `description`,
`language`, `sitename`, `extractor` (`htmlsift` / `pulpie` / `innertext` / `pypdf` / `raw`),
`fetcher` (`http` / `browser` / `http-memory` / `http-fallback`).

**Open WebUI**: Admin Settings → Web Search → Loader → Web Loader Engine = `external`,
URL = `http://<host>:11237/crawl`, API key = the service's `API_KEY` (or empty).

## Hermes Agent plugin

[`hermes-plugin/sift-fetch/`](hermes-plugin/sift-fetch/) registers an extract-only web backend
named `sift-fetch`. It needs only `httpx` (already in Hermes) and talks to the service over HTTP.

```sh
mkdir -p ~/.hermes/plugins/web && cp -r hermes-plugin/sift-fetch ~/.hermes/plugins/web/
hermes plugins enable sift-fetch
echo 'SIFT_FETCH_URL=http://127.0.0.1:11237' >> ~/.hermes/.env
```

```yaml
# ~/.hermes/config.yaml
web:
  search_backend: searxng      # any search backend
  extract_backend: sift-fetch
```

Optional: `SIFT_FETCH_API_KEY` (when the service has `API_KEY`), `SIFT_FETCH_TIMEOUT` (s, default 120).

## Configuration

Environment variables (see [`config.py`](src/sift_fetch/config.py) for all of them):

| Variable | Default | |
|---|---|---|
| `HOST` / `PORT` | `127.0.0.1` / `11237` | bind address |
| `API_KEY` | empty | require `Authorization: Bearer <key>` |
| `CONCURRENCY` | `8` | pages rendered in the browser at once |
| `ALLOW_PRIVATE` | `false` | allow LAN/loopback targets (SSRF guard off) |
| `HTMLSIFT_MODE` | `auto` | `base` (torch) / `mini` (ONNX, CPU) / `auto` |
| `FALLBACK` | `pulpie` | model to try when htmlsift finds nothing; empty = none |
| `FAST_PATH` | `true` | try plain HTTP before the browser |
| `DOMAIN_MEMORY_FILE` | `~/.local/state/sift-fetch/domains.json` | per-host browser memory; empty = in memory only |
| `MAX_CHARS` | `0` | truncate Markdown (0 = never) |
