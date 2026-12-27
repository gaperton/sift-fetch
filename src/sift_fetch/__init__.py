"""sift-fetch: web pages -> main content as Markdown, for LLMs.

Open WebUI POSTs {"urls": [...]} to /crawl (optionally with "Authorization: Bearer <API key>")
and gets a JSON list of {"page_content": str, "metadata": {...}}, one item per URL. The Hermes
plugin (hermes_plugin/ at the repository root) runs this server itself and calls the same endpoint.

Per URL (pipeline.py):
  1. Fast path (pipeline.py + http/fetch.py): plain HTTP GET + extraction (http/content.py
     decodes/sniffs; content.py dispatches raw bodies). Good enough for most static pages, JSON
     and plain text (~0.1-1 s). PDFs (pdf/extract.py): pdf-inspector first, then MinerU for
     formulas, damaged tables and scans when it is installed.
  2. http/heuristics.py decides whether that result is usable. If not (non-2xx, anti-bot page,
     JS app shell, consent wall, script junk...), the page is rendered in Chromium
     (http/browser.py, which encapsulates Playwright): waits for hydration, sits out anti-bot
     interstitials, strips overlays. http/memory.py remembers per host whether the browser was
     worth it.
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
