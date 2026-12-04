"""Demo sessions: opaque bearer tokens (hash stored), profile binding and demo verification.

Picking a profile does not verify anyone. Only `verify` (correct demo code for the profile the
session was created with) sets `verified_customer_id`; the LLM can never change it.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import asyncpg

from app.core.errors import AppError
from app.services.demo_identity import verify_code

MAX_LIFETIME = timedelta(hours=12)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class SessionRecord:
    id: uuid.UUID
    demo_customer_id: str
    demo_display_name: str
    verified_customer_id: str | None
    verified_at: datetime | None
    verify_attempts: int
    active_order_id: str | None
    created_at: datetime
    expires_at: datetime

    @property
    def verified(self) -> bool:
        return self.verified_customer_id is not None


_SELECT = """
select s.id, s.demo_customer_id, c.display_name as demo_display_name, s.verified_customer_id,
       s.verified_at, s.verify_attempts, s.active_order_id, s.created_at, s.expires_at
from sessions s join customers c on c.id = s.demo_customer_id
"""


def _record(r: asyncpg.Record) -> SessionRecord:
    return SessionRecord(**dict(r))


async def create_session(
    conn: asyncpg.Connection, demo_key: str, *, ttl_s: int, now: datetime | None = None
) -> tuple[SessionRecord, str]:
    now = now or datetime.now(UTC)
    customer_id = await conn.fetchval("select id from customers where demo_key = $1", demo_key)
    if customer_id is None:
        raise AppError("unknown_profile", "Unknown demo profile.", status=404)
    token = secrets.token_urlsafe(32)
    sid = await conn.fetchval(
        "insert into sessions (token_hash, demo_customer_id, expires_at, created_at, last_seen_at)"
        " values ($1, $2, $3, $4, $4) returning id",
        hash_token(token),
        customer_id,
        now + timedelta(seconds=ttl_s),
        now,
    )
    rec = await load_session(conn, sid)
    assert rec is not None
    return rec, token


async def load_session(conn: asyncpg.Connection, session_id: uuid.UUID) -> SessionRecord | None:
    r = await conn.fetchrow(_SELECT + " where s.id = $1", session_id)
    return _record(r) if r else None


async def authenticate(
    conn: asyncpg.Connection, token: str | None, *, ttl_s: int, now: datetime | None = None
) -> SessionRecord:
    """Resolve a bearer token. Sliding inactivity expiry, capped at a maximum lifetime."""
    if not token:
        raise AppError("auth_required", "A session token is required.", status=401)
    now = now or datetime.now(UTC)
    r = await conn.fetchrow(_SELECT + " where s.token_hash = $1", hash_token(token))
    if r is None:
        raise AppError("auth_required", "Session not found. Start a new session.", status=401)
    rec = _record(r)
    if rec.expires_at <= now:
        raise AppError("session_expired", "Session expired. Start a new session.", status=401)
    new_expiry = min(now + timedelta(seconds=ttl_s), rec.created_at + MAX_LIFETIME)
    await conn.execute(
        "update sessions set last_seen_at = $2, expires_at = $3 where id = $1",
        rec.id,
        now,
        new_expiry,
    )
    return rec


async def verify(
    conn: asyncpg.Connection, session: SessionRecord, code: str, *, max_attempts: int
) -> SessionRecord:
    """Check the demo code for the session's profile. Attempts are limited per session."""
    if session.verified:
        return session
    # Errors are raised after the transaction commits, so a failed attempt is always counted.
    error: AppError | None = None
    async with conn.transaction():
        row = await conn.fetchrow(
            "select s.verify_attempts, c.verification_secret_hash from sessions s"
            " join customers c on c.id = s.demo_customer_id where s.id = $1 for update of s",
            session.id,
        )
        code = "".join(ch for ch in code if ch.isdigit())
        if row["verify_attempts"] >= max_attempts:
            error = AppError(
                "verification_locked", "Too many attempts. Start a new session.", status=429
            )
        elif not verify_code(session.demo_customer_id, code, row["verification_secret_hash"]):
            await conn.execute(
                "update sessions set verify_attempts = verify_attempts + 1 where id = $1",
                session.id,
            )
            left = max_attempts - row["verify_attempts"] - 1
            error = AppError(
                "verification_failed",
                f"That code is not correct. {left} attempt(s) left.",
                status=400,
            )
        else:
            await conn.execute(
                "update sessions set verified_customer_id = demo_customer_id,"
                " verified_at = now() where id = $1",
                session.id,
            )
    if error is not None:
        raise error
    rec = await load_session(conn, session.id)
    assert rec is not None
    return rec


async def set_active_order(conn: asyncpg.Connection, session_id: uuid.UUID, order_id: str) -> None:
    await conn.execute(
        "update sessions set active_order_id = $2 where id = $1", session_id, order_id
    )


async def recent_messages(
    conn: asyncpg.Connection, session_id: uuid.UUID, limit: int = 12
) -> list[asyncpg.Record]:
    rows = await conn.fetch(
        "select turn_id, role, content, modality, status, citations, created_at from messages"
        " where session_id = $1 order by created_at desc, id desc limit $2",
        session_id,
        limit,
    )
    return list(reversed(rows))
