"""sift-fetch: web pages -> main content as Markdown, for LLMs.

Open WebUI POSTs {"urls": [...]} to /crawl (optionally with "Authorization: Bearer <API key>")
and gets a JSON list of {"page_content": str, "metadata": {...}}, one item per URL. The Hermes
plugin (hermes_plugin/ at the repository root) runs this server itself and calls the same endpoint.

Per URL (pipeline.py), using the per-process runtime (runtime.py: HtmlRuntime, HttpRuntime, PdfRuntime):
  1. Fast path (runtime.http.fetch + content.py): plain HTTP GET + extraction (content.py decodes and
     sniffs the body and dispatches it). The runtime's HTTP fetch runs raw-HTML
     anti-bot/JS-shell/consent checks itself and escalates to Chromium when needed. Good enough for
     most static pages, JSON and plain text (~0.1-1 s). PDFs (pdf/runtime.py): pdf-inspector first,
     then MinerU for formulas, damaged tables and scans when it is installed.
  2. Markdown heuristics (heuristics.py) check the extracted result and pipeline escalates with
     `runtime.http.fetch(url, force_browser=True)` if it is too short or contains script junk.
     runtime.memory remembers per host whether the browser was worth it.
  3. Main content (html/models.py, html/extract.py): htmlsift selects it; Pulpie gets a try when
     htmlsift is unsure or keeps a tiny share of a big page, and replaces it only when its result is
     twice as long (html.extract.FALLBACK_*). html/restore.py puts back the cells and rows htmlsift
     pruned out of a data table it kept; html.extract.restore_card_links puts back teaser links the
     model dropped.
  4. Markdown (html/extract.py): tidy_main_html fixes what the converter gets wrong (forms, in-page
     TOCs, layout tables vs data tables, merged cells, links around whole teaser cards, tracking
     parameters, image captions), then html-to-markdown renders it; the page's visible text is the
     last resort. html/tables.py holds the layout/data table rules both steps use.

Debug: GET /fetch?url=... returns the Markdown as text/plain. Quality checks: tests/ and bench/.
"""
