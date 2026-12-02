# Regression datasets

Frozen pages with reference output, for measuring what a change to sift-fetch's extraction does.
Three sets, 1098 pages in all, downloaded at pinned commits (every file hash-checked, ~180 MB,
git-ignored): the two public benchmarks from Hugging Face, the 42 saved pages from
[gaperton/sift-fetch-tests](https://github.com/gaperton/sift-fetch-tests).

```sh
python bench/data/fetch.py        # all three -> bench/data/wcxb/, bench/data/wmb/, bench/data/snapshots/
python bench/data/fetch.py snap   # one
```

`loaders.py` reads all three (standard library only):

```python
import sys; sys.path.insert(0, "bench/data")
from loaders import pages, ground_truth

gt = ground_truth("wcxb")
for page_id, url, html in pages("wcxb"):
    ...  # extract from html, compare with gt[page_id]
```

| Name | Pages | Reference | What it covers |
|---|---|---|---|
| `wcxb` | 511 | main-content text, must-have and must-not-have snippets, page type | articles, forums, products, listings, docs, services: mostly English |
| `wmb` | 545 | Markdown of the main content, difficulty level | mixed languages and page kinds; code blocks and tables in the reference |
| `snap` | 42 | a few phrases the main content must contain, category | pages people actually search for: docs, articles, Q&A, news front pages, JS-heavy sites |

## wcxb: Web Content Extraction Benchmark (test split)

- Source: [murrough-foley/web-content-extraction-benchmark](https://huggingface.co/datasets/murrough-foley/web-content-extraction-benchmark)
  on Hugging Face, commit `be72432cfa012ac918af47010bf106a2801afeef`, `test/` only (`dev/` is not used).
  Same files as [the GitHub repository](https://github.com/Murrough-Foley/web-content-extraction-benchmark)
  at `62ff86d`, where the pages are gzipped.
- License: CC BY 4.0, © 2026 Murrough Foley (`wcxb/LICENSE` and `wcxb/README.md` come with the download).
- Files: `wcxb/html/<id>.html` (page), `wcxb/ground-truth/<id>.json` (reference: `ground_truth.main_content`,
  `.with`, `.without`; page type in `_internal.page_type.primary`).
- Note: rs-trafilatura comes from the same author, so its WCXB scores may flatter it.

## wmb: WebMainBench (545-page set)

- Source: [opendatalab/WebMainBench](https://huggingface.co/datasets/opendatalab/WebMainBench),
  `WebMainBench_545.jsonl` at commit `5da0972e9b58d0c7891ae75053ced97c268f52e3` (sha256 `0efaa4b4...c537e`).
- License: Apache-2.0 (per the dataset card), © OpenDataLab.
- File: `wmb/WebMainBench_545.jsonl` (109 MB). One JSON object per line: `track_id`, `url`, `html`,
  `groundtruth_content` (reference Markdown), `meta` (`level`, `language`, `code`, `table`...).

## snap: 42 saved pages

- Source: [gaperton/sift-fetch-tests](https://github.com/gaperton/sift-fetch-tests) at commit `2831cc6`,
  each file checked against `snapshots.sha256` here. Kept out of this repository so the Hermes plugin
  installs small and its install scanner does not read third-party pages as plugin code.
- Rendered by sift-fetch's predecessor in headless Chromium on 2026-11-28: the DOM before overlay
  cleanup, scripts stripped, `<base href>` set to the original URL so relative links resolve. Seven
  files later got a `<meta charset="utf-8">`.
- `snapshots/manifest.json` lists 45 URLs with category and must-contain phrases; three have no page
  (`18` is a PDF, `28` and `37` were blocked by anti-bot protection), so 42 are usable.
- No full reference text: compare versions against each other (size, junk, must-contain phrases)
  or with an LLM judge against the page source.
- The pages belong to their publishers; they are here only to test extraction.
