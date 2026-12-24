import asyncio
import contextlib
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import time

from fastapi import Request, Response

from . import metrics, news, rag, store
from .api import router as api_router
from .governance import router as governance_router
from .security import harden, router as security_router

VERSION = "3.0.0"
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"

async def keep_news_fresh():
    """Re-read the free feeds every AGARTHA_NEWS_MINUTES (default 15; 0 turns it off) while the server runs."""
    minutes = float(os.getenv("AGARTHA_NEWS_MINUTES", "15") or 0)
    while minutes > 0:
        with contextlib.suppress(Exception):
            await asyncio.to_thread(news.refresh)
        await asyncio.sleep(minutes * 60)


async def fill_library():
    """Download the built-in research papers when the library is empty. They are not in the repository because they are not ours to share."""
    if not rag.library():
        for link in rag.SEED:
            with contextlib.suppress(Exception):  # One dead link must not stop the rest.
                await asyncio.to_thread(rag.add_url, link)


@contextlib.asynccontextmanager
async def lifespan(_):
    store.connect().close()  # Puts the shipped companies in place before anything else opens the database.
    tasks = [asyncio.create_task(keep_news_fresh()), asyncio.create_task(fill_library())]
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="Agartha distress API", version=VERSION, lifespan=lifespan)
for router in (api_router, security_router, governance_router):
    app.include_router(router)


@app.middleware("http")
async def measure(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    metrics.observe(request, response, started)
    return response


@app.get("/metrics", include_in_schema=False)
def scrape():
    """Prometheus scrape target for Grafana. Local and read-only; keep it off the public internet."""
    return Response(metrics.render(), media_type="text/plain; version=0.0.4")


app.get("/api/v1/health")(lambda: {"status": "ok", "version": VERSION})
harden(app)

if (DIST / "index.html").is_file():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")
    app.get("/", include_in_schema=False)(lambda: FileResponse(DIST / "index.html"))
