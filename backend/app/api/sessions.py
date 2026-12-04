"""Demo profiles, sessions and demo identity verification."""

from __future__ import annotations

import json

import asyncpg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.deps import client_ip, current_session, limiter
from app.config import Settings, get_settings
from app.db.pool import db_pool
from app.services import action_service
from app.services.demo_identity import demo_code
from app.services.session_service import (
    SessionRecord,
    create_session,
    recent_messages,
    verify,
)

router = APIRouter(prefix="/api/v1", tags=["sessions"])

DEMO_LABEL = (
    "Demo only: this code stands in for a real identity check. In a real store it would be "
    "sent to the customer, never shown on screen."
)


@router.get("/demo/profiles")
async def demo_profiles(pool: asyncpg.Pool = Depends(db_pool)) -> dict:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "select c.demo_key, c.display_name, m.tier, k.status as contract_status"
            " from customers c join memberships m on m.customer_id = c.id"
            " left join lateral (select status from contracts where membership_id = m.id"
            "   order by starts_at desc limit 1) k on true order by c.id"
        )
    return {
        "notice": "All profiles, orders and agreements are synthetic.",
        "profiles": [
            {
                "demo_key": r["demo_key"],
                "display_name": r["display_name"],
                "subscription_tier": r["tier"],
                "contract_status": r["contract_status"],
            }
            for r in rows
        ],
    }


class CreateSessionRequest(BaseModel):
    demo_key: str = Field(pattern=r"^[a-z0-9-]{3,40}$")


@router.post("/sessions", status_code=201)
async def new_session(
    body: CreateSessionRequest,
    request: Request,
    pool: asyncpg.Pool = Depends(db_pool),
    settings: Settings = Depends(get_settings),
) -> dict:
    limiter(request, "sessions", settings.rate_limit_sessions_per_hour, 3600).check(
        client_ip(request, settings), "new sessions"
    )
    async with pool.acquire() as conn:
        rec, token = await create_session(conn, body.demo_key, ttl_s=settings.session_ttl_seconds)
    return {
        "session_id": str(rec.id),
        "token": token,
        "expires_at": rec.expires_at.isoformat(),
        "profile": {"demo_key": body.demo_key, "display_name": rec.demo_display_name},
        "verified": False,
        "demo_verification": {
            "code": demo_code(body.demo_key, settings.app_secret.get_secret_value()),
            "label": DEMO_LABEL,
        },
    }


class VerifyRequest(BaseModel):
    code: str = Field(min_length=4, max_length=12)


@router.post("/sessions/verify")
async def verify_session(
    body: VerifyRequest,
    session: SessionRecord = Depends(current_session),
    pool: asyncpg.Pool = Depends(db_pool),
    settings: Settings = Depends(get_settings),
) -> dict:
    async with pool.acquire() as conn:
        rec = await verify(conn, session, body.code, max_attempts=settings.verify_max_attempts)
    return {"verified": rec.verified, "customer_name": rec.demo_display_name}


@router.get("/sessions/me")
async def session_state(
    session: SessionRecord = Depends(current_session), pool: asyncpg.Pool = Depends(db_pool)
) -> dict:
    """Everything needed to restore the UI after a reload or reconnect."""
    async with pool.acquire() as conn:
        msgs = await recent_messages(conn, session.id, limit=50)
        pending = await action_service.active_pending(conn, session.id)
        receipts = await conn.fetch(
            "select result from pending_actions where session_id = $1 and status = 'committed'"
            " order by updated_at",
            session.id,
        )
    return {
        "session_id": str(session.id),
        "profile": {"display_name": session.demo_display_name},
        "verified": session.verified,
        "expires_at": session.expires_at.isoformat(),
        "messages": [
            {
                "turn_id": str(m["turn_id"]),
                "role": m["role"],
                "content": m["content"],
                "modality": m["modality"],
                "status": m["status"],
                "citations": json.loads(m["citations"])
                if isinstance(m["citations"], str)
                else m["citations"],
                "created_at": m["created_at"].isoformat(),
            }
            for m in msgs
        ],
        "pending_action": pending,
        "receipts": [json.loads(r["result"]) for r in receipts],
    }
