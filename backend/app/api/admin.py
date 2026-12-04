"""Admin-only demo reset. Protected by ADMIN_TOKEN; disabled (404) when no token is configured."""

from __future__ import annotations

import hmac

import asyncpg
from fastapi import APIRouter, Depends, Header

from app.config import Settings, get_settings
from app.core.errors import AppError
from app.db.pool import db_pool
from app.seed.fixtures import DemoClock, load_fixture_file, load_fixtures
from app.services.policy_config import load_policy_rules

router = APIRouter(prefix="/api/v1/admin", tags=["admin"], include_in_schema=False)


def require_admin(
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    if settings.admin_token is None:
        raise AppError("not_found", "Not found.", status=404)
    expected = f"Bearer {settings.admin_token.get_secret_value()}"
    if authorization is None or not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise AppError("unauthorized", "Admin token required.", status=401)


@router.post("/reset-demo", dependencies=[Depends(require_admin)])
async def reset_demo(
    settings: Settings = Depends(get_settings), pool: asyncpg.Pool = Depends(db_pool)
) -> dict:
    """Delete all action records and restore the demo fixtures, atomically."""
    rules = load_policy_rules(settings.policy_rules_path)
    fx = load_fixture_file(settings.seed_path)
    clock = DemoClock.for_rules(rules, settings.demo_base_date)
    async with pool.acquire() as conn:
        counts = await load_fixtures(
            conn, fx, clock=clock, rules=rules, app_secret=settings.app_secret.get_secret_value()
        )
    return {"status": "reset", "base_date": clock.base_date.isoformat(), "rows": counts}
