from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import admin, chat, health, policies, sessions, voice
from app.config import get_settings
from app.core.errors import install_error_handlers
from app.db.pool import close_pool


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await close_pool(app.state)


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = FastAPI(
        title="SoleSupport AI API",
        version="0.1.0",
        docs_url=None if settings.is_production else "/docs",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["authorization", "content-type", "x-request-id"],
    )
    install_error_handlers(app)
    app.include_router(health.router)
    app.include_router(voice.router)
    app.include_router(policies.router)
    app.include_router(sessions.router)
    app.include_router(chat.router)
    app.include_router(admin.router)
    return app


app = create_app()
