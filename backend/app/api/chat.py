"""Chat turns, live event streaming, cancellation, traces and explicit action confirmation.

`POST /api/v1/chat/stream` streams the unified event envelopes as Server-Sent Events while the
turn runs (fetch + ReadableStream on the client, so the request can carry a JSON body and the
bearer token). `POST /api/v1/chat` returns the same turn as one JSON document.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import asyncpg
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import coordinator, current_session
from app.config import Settings, get_settings
from app.core.cancellation import CancellationToken
from app.core.errors import AppError
from app.core.events import EventEnvelope
from app.core.turn_coordinator import FAULTS, TurnCoordinator
from app.db.pool import db_pool
from app.services import action_service
from app.services.action_service import ActionError
from app.services.policy_config import load_policy_rules
from app.services.session_service import SessionRecord

router = APIRouter(prefix="/api/v1", tags=["chat"])
log = logging.getLogger("solesupport.chat")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    simulate_failures: list[str] = Field(default_factory=list, max_length=4)


@router.post("/chat")
async def chat(
    body: ChatRequest,
    session: SessionRecord = Depends(current_session),
    coord: TurnCoordinator = Depends(coordinator),
    settings: Settings = Depends(get_settings),
) -> dict:
    faults = _faults(body, settings)
    result = await coord.handle_turn(session, body.message, modality="chat", faults=faults)
    return result.__dict__


def _faults(body: ChatRequest, settings: Settings) -> frozenset[str]:
    faults = frozenset(body.simulate_failures)
    if faults and not settings.demo_failure_injection:
        raise AppError("failure_injection_disabled", "Failure injection is off.", status=403)
    if faults - FAULTS:
        raise AppError(
            "invalid_request", f"Unknown failures: {sorted(faults - FAULTS)}", status=422
        )
    return faults


def _sse(event: str, data: Any, event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@router.post("/chat/stream")
async def chat_stream(
    body: ChatRequest,
    session: SessionRecord = Depends(current_session),
    coord: TurnCoordinator = Depends(coordinator),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    faults = _faults(body, settings)
    if coord.busy(session.id):
        raise AppError("turn_in_progress", "Please wait for the current reply.", status=409)
    queue: asyncio.Queue = asyncio.Queue()
    cancel = CancellationToken()

    async def sink(env: EventEnvelope) -> None:
        await queue.put(env)

    async def run() -> None:
        try:
            await coord.handle_turn(
                session, body.message, modality="chat", cancel=cancel, sink=sink, faults=faults
            )
        except AppError as exc:
            await queue.put({"code": exc.code, "message": exc.message, "retryable": exc.retryable})
        except Exception:  # noqa: BLE001 - surface a safe error, details stay in server logs
            log.exception("chat stream turn failed")
            await queue.put(
                {"code": "internal_error", "message": "Something went wrong.", "retryable": True}
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())

    async def events():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if item is None:
                    break
                if isinstance(item, dict):
                    yield _sse("error", item)
                    continue
                yield _sse(item.type, item.model_dump(mode="json"), item.seq)
        finally:
            if not task.done():  # client went away: stop the turn at the next safe point
                cancel.cancel("client_disconnected")

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/chat/cancel")
async def cancel_turn(
    session: SessionRecord = Depends(current_session),
    coord: TurnCoordinator = Depends(coordinator),
) -> dict:
    """Stop the session's running turn. Committed actions are kept; nothing is undone."""
    return {"cancelled": coord.cancel_active(session.id)}


@router.get("/sessions/me/turns")
async def session_turns(
    limit: int = Query(default=20, ge=1, le=50),
    session: SessionRecord = Depends(current_session),
    pool: asyncpg.Pool = Depends(db_pool),
) -> dict:
    """Recorded trace events per turn for the inspector, newest last. Session-scoped."""
    async with pool.acquire() as conn:
        turns = await conn.fetch(
            "select turn_id, content, min(created_at) as at from messages"
            " where session_id = $1 and role = 'user' group by turn_id, content"
            " order by at desc limit $2",
            session.id,
            limit,
        )
        ids = [t["turn_id"] for t in turns]
        rows = await conn.fetch(
            "select turn_id, seq, type, sanitized_payload, created_at from trace_events"
            " where session_id = $1 and turn_id = any($2) order by turn_id, seq",
            session.id,
            ids,
        )
    by_turn: dict[str, list] = {}
    for r in rows:
        payload = r["sanitized_payload"]
        by_turn.setdefault(str(r["turn_id"]), []).append(
            {
                "type": r["type"],
                "seq": r["seq"],
                "turn_id": str(r["turn_id"]),
                "session_id": str(session.id),
                "timestamp": r["created_at"].isoformat(),
                "payload": json.loads(payload) if isinstance(payload, str) else payload,
            }
        )
    return {
        "turns": [
            {
                "turn_id": str(t["turn_id"]),
                "user_text": t["content"],
                "started_at": t["at"].isoformat(),
                "events": by_turn.get(str(t["turn_id"]), []),
            }
            for t in reversed(turns)
        ]
    }


@router.post("/actions/{action_id}/confirm")
async def confirm_action(
    action_id: str,
    session: SessionRecord = Depends(current_session),
    pool: asyncpg.Pool = Depends(db_pool),
    settings: Settings = Depends(get_settings),
) -> dict:
    """The UI Confirm button: same deterministic execution as a conversational yes."""
    if not session.verified:
        raise AppError("auth_required", "Verify first.", status=401)
    rules = load_policy_rules(settings.policy_rules_path)
    now = datetime.now(UTC)
    async with pool.acquire() as conn:
        try:
            receipt = await action_service.execute_return(
                conn,
                session_id=session.id,
                customer_id=session.verified_customer_id,
                now=now,
                rules=rules,
                pending_id=action_id,
            )
        except ActionError as exc:
            status = 404 if exc.code == "NOT_FOUND" else 409
            raise AppError(
                exc.code.lower(), exc.message, status=status, retryable=exc.retryable
            ) from exc
        if not receipt["duplicate"]:
            await _record_assistant_note(
                conn,
                session.id,
                f"Return {receipt['return_id']} was started from the Confirm button for order "
                f"{receipt['order_number']} (expected refund "
                f"${receipt['expected_refund_cents'] / 100:.2f}, paid after inspection).",
            )
    return {"receipt": receipt}


@router.post("/actions/{action_id}/cancel")
async def cancel_action(
    action_id: str,
    session: SessionRecord = Depends(current_session),
    pool: asyncpg.Pool = Depends(db_pool),
) -> dict:
    async with pool.acquire() as conn:
        cancelled = await action_service.cancel_pending(
            conn, session.id, datetime.now(UTC), action_id
        )
    if cancelled is None:
        raise AppError("not_found", "No pending action with that id.", status=404)
    return {"cancelled": cancelled}


async def _record_assistant_note(conn: asyncpg.Connection, session_id, text: str) -> None:
    """Keep conversation memory consistent when an action happens outside a chat turn."""
    await conn.execute(
        "insert into messages (session_id, turn_id, role, content, modality)"
        " values ($1, $2, 'assistant', $3, 'chat')",
        session_id,
        uuid.uuid4(),
        text,
    )
