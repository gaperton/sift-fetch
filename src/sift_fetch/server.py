"""HTTP API: Open WebUI loader endpoint (/crawl, also used by the Hermes plugin), debug endpoint
(/fetch), health. Run: sift-fetch (uvicorn on HOST:PORT); sift-fetch --prefetch downloads the model
weights and Chromium, then exits."""
import asyncio
import hmac
import sys
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from .config import ALLOW_PRIVATE, API_KEY, CONCURRENCY, HOST, IDLE_EXIT, MAX_URLS, PORT, log
from .html import close as close_html, initialize as initialize_html
from .http import close, initialize
from .memory import memory
from .pdf import stop_mineru
from .pipeline import to_document


_server: Any = None  # the uvicorn.Server, for the idle exit
_activity = {"last": time.monotonic(), "busy": 0}  # requests other than /health


async def idle_exit():
    """Stop the server after IDLE_EXIT s without requests (set when a client such as the Hermes
    plugin starts it on demand: it frees the models' memory and is started again when needed)."""
    while True:
        await asyncio.sleep(min(30.0, IDLE_EXIT))
        if not _activity["busy"] and time.monotonic() - _activity["last"] > IDLE_EXIT:
            log.info("no requests for %.0f s, exiting", IDLE_EXIT)
            if _server is not None:
                _server.should_exit = True
            return


@asynccontextmanager
async def lifespan(_app):
    await asyncio.to_thread(initialize_html)
    await initialize()
    idle_task = None
    if IDLE_EXIT > 0 and _server is not None:
        _activity["last"] = time.monotonic()
        idle_task = asyncio.create_task(idle_exit())
    log.info("ready on %s:%d (concurrency %d, inbound auth %s, private targets %s%s)", HOST, PORT, CONCURRENCY,
             "on" if API_KEY else "OFF", "allowed" if ALLOW_PRIVATE else "blocked",
             f", exits after {IDLE_EXIT:.0f} s idle" if idle_task else "")
    try:
        yield
    finally:
        if idle_task is not None:
            idle_task.cancel()
        memory.save()
        await close()
        close_html()
        stop_mineru()


app = FastAPI(title="sift-fetch", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def track_activity(request: Request, call_next):
    if request.url.path == "/health":  # a health poller must not keep an idle server alive
        return await call_next(request)
    _activity["busy"] += 1
    try:
        return await call_next(request)
    finally:
        _activity["busy"] -= 1
        _activity["last"] = time.monotonic()


def authorized(request: Request):
    if not API_KEY:
        return True
    got = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    return hmac.compare_digest(got.encode(), API_KEY.encode())


def clean_urls(urls):
    return [u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://"))][:MAX_URLS]


@app.get("/health")
async def health():
    ok = await initialize()
    return JSONResponse({"status": "ok" if ok else "degraded"}, status_code=200 if ok else 503)


@app.post("/")
@app.post("/crawl")
@app.post("/load")
async def crawl(request: Request):
    if not authorized(request):
        log.info("401 from %s", request.client.host if request.client else "?")
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    try:
        body = await request.json()
        urls = clean_urls(body.get("urls") or [])
    except (ValueError, AttributeError) as e:
        return JSONResponse({"error": "invalid json", "detail": str(e)}, status_code=400)
    if not urls:
        return []
    log.info("request from %s: %d URLs", request.client.host if request.client else "?", len(urls))
    return await asyncio.gather(*(to_document(u) for u in urls))


@app.get("/fetch")
async def fetch_one(request: Request, url: str = Query(...)):
    if not authorized(request):
        return PlainTextResponse("unauthorized", status_code=401)
    if not clean_urls([url]):
        return PlainTextResponse("bad url", status_code=400)
    doc = await to_document(url)
    if not doc["page_content"]:
        return PlainTextResponse(f"error: {doc['metadata'].get('error')}", status_code=502)
    return PlainTextResponse(doc["page_content"])


def prefetch():
    """Download what a first start needs, so it does not happen inside a request: the model weights
    (Hugging Face cache) and Playwright's Chromium. Then launch the browser once, which fails on a
    Linux host without Chromium's system libraries."""
    initialize_html()
    asyncio.run(initialize(prefetch=True))
    log.info("prefetch done: browser ok")


def main():
    global _server
    if sys.argv[1:] == ["--prefetch"]:
        return prefetch()
    import uvicorn
    _server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, access_log=False))
    _server.run()


if __name__ == "__main__":
    main()
