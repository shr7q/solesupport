"""Shared request dependencies: the authenticated session and the turn coordinator."""

from __future__ import annotations

import asyncpg
from fastapi import Depends, Header, Request

from app.config import Settings, get_settings
from app.core.errors import AppError
from app.core.limits import SlidingWindowLimiter
from app.core.turn_coordinator import TurnCoordinator
from app.db.pool import db_pool
from app.services.session_service import SessionRecord, authenticate


def bearer(authorization: str | None = Header(default=None)) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


async def current_session(
    request: Request,
    token: str | None = Depends(bearer),
    settings: Settings = Depends(get_settings),
) -> SessionRecord:
    if not token:  # reject before touching the database
        raise AppError("auth_required", "A session token is required.", status=401)
    pool = await db_pool(request, settings)
    async with pool.acquire() as conn:
        return await authenticate(conn, token, ttl_s=settings.session_ttl_seconds)


async def coordinator(
    request: Request,
    pool: asyncpg.Pool = Depends(db_pool),
    settings: Settings = Depends(get_settings),
) -> TurnCoordinator:
    """Built lazily from env and cached on the app. Tests may set app.state.coordinator."""
    existing = getattr(request.app.state, "coordinator", None)
    if existing is not None:
        return existing
    from app.core.factory import build_coordinator

    coord = build_coordinator(settings, pool)
    request.app.state.coordinator = coord
    return coord


def client_ip(request: Request, settings: Settings) -> str:
    """Client address; X-Forwarded-For only when the deployment trusts its proxy."""
    if settings.trust_proxy_headers:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd.strip():
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def limiter(request: Request, name: str, limit: int, window_s: float) -> SlidingWindowLimiter:
    """Per-app limiter instances (kept on app.state so tests get fresh ones per app)."""
    store = getattr(request.app.state, "limiters", None)
    if store is None:
        store = request.app.state.limiters = {}
    if name not in store:
        store[name] = SlidingWindowLimiter(limit, window_s)
    return store[name]
