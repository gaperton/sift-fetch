"""HTTP API: Open WebUI loader endpoint (/crawl, also used by the Hermes plugin), debug endpoint
(/fetch), health. Run: sift-fetch (uvicorn on HOST:PORT)."""
import asyncio
import hmac
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from . import httpfetch, models
from .browser import bm
from .config import ALLOW_PRIVATE, API_KEY, CONCURRENCY, HOST, MAX_URLS, PORT, log
from .memory import memory
from .pipeline import to_document


WATCHDOG_EVERY = 30  # s


async def watchdog():
    """Relaunch the browser when it (or the Playwright driver) has died, before a request finds out."""
    while True:
        await asyncio.sleep(WATCHDOG_EVERY)
        await check_browser()


async def check_browser():
    if not await bm.probe():
        try:
            await asyncio.wait_for(bm.get(), 20)
        except Exception as e:
            log.warning("browser recovery failed: %r", e)
    return bm.healthy()


@asynccontextmanager
async def lifespan(_app):
    await asyncio.to_thread(models.load)
    await bm.start()
    dog = asyncio.create_task(watchdog())
    log.info("ready on %s:%d (concurrency %d, inbound auth %s, private targets %s)", HOST, PORT, CONCURRENCY,
             "on" if API_KEY else "OFF", "allowed" if ALLOW_PRIVATE else "blocked")
    yield
    dog.cancel()
    memory.save()
    await httpfetch.aclose()
    await bm.stop()


app = FastAPI(title="sift-fetch", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def authorized(request: Request):
    if not API_KEY:
        return True
    got = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    return hmac.compare_digest(got.encode(), API_KEY.encode())


def clean_urls(urls):
    return [u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://"))][:MAX_URLS]


@app.get("/health")
async def health():
    ok = await check_browser()
    return JSONResponse({"status": "ok" if ok else "degraded", **models.info()}, status_code=200 if ok else 503)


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


def main():
    import uvicorn
    uvicorn.run(app, host=HOST, port=PORT, access_log=False)


if __name__ == "__main__":
    main()
