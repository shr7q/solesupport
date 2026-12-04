"""asyncpg pool stored on the FastAPI app, created lazily and closed by the app lifespan."""

from __future__ import annotations

import asyncio

import asyncpg
from fastapi import Depends, Request

from app.config import Settings, get_settings
from app.core.errors import AppError


async def _create(settings: Settings) -> asyncpg.Pool:
    if settings.database_url is None:
        raise AppError("database_unavailable", "Database is not configured.", status=503)
    # statement_cache_size=0 keeps us compatible with transaction poolers (Supabase).
    return await asyncpg.create_pool(
        settings.database_url.get_secret_value(),
        min_size=1,
        max_size=10,
        statement_cache_size=0,
        command_timeout=15,
    )


async def db_pool(request: Request, settings: Settings = Depends(get_settings)) -> asyncpg.Pool:
    state = request.app.state
    if getattr(state, "db_pool", None) is None:
        if getattr(state, "db_pool_lock", None) is None:
            state.db_pool_lock = asyncio.Lock()  # no await before this: safe on one loop
        async with state.db_pool_lock:
            if getattr(state, "db_pool", None) is None:
                state.db_pool = await _create(settings)
    return state.db_pool


async def close_pool(state) -> None:
    pool = getattr(state, "db_pool", None)
    if pool is not None:
        state.db_pool = None
        await pool.close()
