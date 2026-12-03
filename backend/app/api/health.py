from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict:
    """Liveness only. No database or provider calls."""
    return {"status": "ok"}


async def _check_database(dsn: str) -> dict:
    import asyncpg

    try:
        conn = await asyncio.wait_for(asyncpg.connect(dsn), timeout=5)
    except Exception as exc:  # noqa: BLE001 - report type only, never the DSN
        return {"ok": False, "error": type(exc).__name__}
    try:
        has_vector = await conn.fetchval(
            "select exists(select 1 from pg_available_extensions where name = 'vector')"
        )
        installed = await conn.fetchval(
            "select exists(select 1 from pg_extension where extname = 'vector')"
        )
        return {"ok": True, "pgvector_available": has_vector, "pgvector_installed": installed}
    finally:
        await conn.close()


@router.get("/readyz")
async def readyz(settings: Settings = Depends(get_settings)) -> JSONResponse:
    """Readiness: config completeness and DB connectivity. Never outputs secret values."""
    missing = settings.missing_for_readiness()
    checks: dict = {
        "config": {"ok": not missing, "missing": missing},
        "voice": {"enabled": settings.voice_enabled, "configured": settings.livekit_configured},
    }
    if settings.database_url is not None:
        checks["database"] = await _check_database(settings.database_url.get_secret_value())
    else:
        checks["database"] = {"ok": False, "error": "not_configured"}

    ready = checks["config"]["ok"] and checks["database"]["ok"]
    return JSONResponse(
        {"status": "ready" if ready else "not_ready", "checks": checks},
        status_code=200 if ready else 503,
    )
