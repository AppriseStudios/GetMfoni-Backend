import asyncio
import contextlib
import logging

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import ensure_indexes, get_database
from app.rotor import get_rotor
from app.routers import auth, orders, tracks
from app.services import poll_once
from app import storage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


def _poll() -> None:
    poll_once(get_database(), get_rotor())


async def _poller(interval: int) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await run_in_threadpool(_poll)
        except Exception:
            log.exception("background poll failed")


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    await run_in_threadpool(ensure_indexes, get_database())
    interval = get_settings().render_poll_seconds
    task = asyncio.create_task(_poller(interval)) if interval > 0 else None
    yield
    if task:
        task.cancel()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Apprise Music API",
        lifespan=lifespan,
        docs_url=None if s.is_production else "/docs",
        redoc_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth.router)
    app.include_router(tracks.router)
    app.include_router(orders.router)
    # Rotor downloads uploaded audio/artwork from here.
    if storage.use_gridfs():

        @app.get("/media/{rel_path:path}", include_in_schema=False)
        def media(rel_path: str):
            found = storage.open_gridfs(rel_path)
            if not found:
                raise HTTPException(404)
            chunks, content_type, length = found
            return StreamingResponse(chunks, media_type=content_type, headers={"Content-Length": str(length)})

    else:
        app.mount("/media", StaticFiles(directory=storage.media_root()), name="media")

    @app.get("/api/health", tags=["health"])
    def health():
        return {"status": "ok"}

    return app


app = create_app()
