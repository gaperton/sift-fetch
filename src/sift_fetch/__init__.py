"""sift-fetch: web pages -> main content as Markdown, for LLMs.

Open WebUI POSTs {"urls": [...]} to /crawl (optionally with "Authorization: Bearer <API key>")
and gets a JSON list of {"page_content": str, "metadata": {...}}, one item per URL. The Hermes
plugin (hermes-plugin/) calls the same endpoint.

Per URL (pipeline.py):
  1. Fast path (httpfetch.py): plain HTTP GET + extraction. Good enough for most static pages,
     JSON and plain text (~0.1-1s). PDFs use pdf-inspector first, then MinerU for formulas/tables
     when installed (pdf.py).
  2. heuristics.py decides whether that result is usable. If not (non-2xx, anti-bot page,
     JS app shell, consent wall, script junk...), the page is rendered in Chromium
     (browser.py): waits for hydration, sits out anti-bot interstitials, strips overlays.
     memory.py remembers per host whether the browser was worth it.
  3. extract.py: a model selects the main content (models.py: htmlsift, then Pulpie when htmlsift
     finds none), html-to-markdown renders it; the visible text is the last resort.

Debug: GET /fetch?url=... returns the Markdown as text/plain.
"""
