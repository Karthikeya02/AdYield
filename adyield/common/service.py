"""FastAPI application factory shared by every service."""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from adyield.common import bus, config, db


def configure_logging() -> None:
    logging.basicConfig(
        level=config.LOG_LEVEL,
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
    )


def create_app(
    title: str,
    *,
    on_startup: Callable[[], None] | None = None,
    background: Callable[[], Awaitable[None]] | None = None,
    init_infra: bool = True,
) -> FastAPI:
    """Build a service app.

    `background` is a coroutine factory for a long-running loop; it is started
    with the app and cancelled on shutdown, so the task's lifetime is tied to
    the app's rather than leaking past it.
    """
    configure_logging()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if init_infra:
            db.ensure_tables()
            bus.ensure_topics()
        if on_startup:
            on_startup()

        task = asyncio.create_task(background()) if background else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title=title, version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok", "service": title}

    return app
