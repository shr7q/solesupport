"""Shared turn coordinator: the single entry point chat and voice both call.

`TurnCoordinator.handle_turn` runs one user turn through the LangGraph agent: it persists the
user and assistant messages, records sanitized trace events, enforces one turn at a time per
session and a total turn timeout, and returns a typed result. `run_turn` is the text-streaming
adapter used by the voice worker; until the worker is wired to a coordinator (phase 5) it
streams the phase 1 voice-proof reply.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import asyncpg

from app.config import Settings
from app.core.cancellation import CancellationToken
from app.core.errors import AppError
from app.core.events import EventEnvelope, EventSequencer
from app.core.limits import BUDGET_MESSAGE, SlidingWindowLimiter, daily_spend_usd
from app.llm.client import LLMClient
from app.llm.types import ChatMessage
from app.rag.embed import EmbeddingClient
from app.services import action_service
from app.services.policy_config import PolicyRules
from app.services.session_service import SessionRecord, load_session, recent_messages

Modality = Literal["chat", "voice"]
EventSink = Callable[[EventEnvelope], Awaitable[None]]
# Demo failure injection: two tool outages and a primary-model outage (planner falls back).
FAULTS = frozenset({"contract_lookup", "policy_retrieval", "llm_primary_unavailable"})

__all__ = ["CancellationToken", "TurnCoordinator", "TurnResult", "run_turn", "STUB_REPLY"]


@dataclass
class TurnResult:
    turn_id: str
    text: str
    citations: list[dict[str, Any]]
    outcome: str
    stream_mode: str
    status: str
    pending_action: dict[str, Any] | None
    receipts: list[dict[str, Any]]
    tickets: list[dict[str, Any]]
    tool_calls: list[dict[str, Any]]
    usage: dict[str, Any]
    events: list[dict[str, Any]] = field(default_factory=list)


class TurnCoordinator:
    def __init__(
        self,
        *,
        pool: asyncpg.Pool,
        settings: Settings,
        rules: PolicyRules,
        llm: LLMClient,
        embedder: EmbeddingClient,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.pool, self.settings, self.rules = pool, settings, rules
        self.llm, self.embedder, self.clock = llm, embedder, clock
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}
        self._active: dict[uuid.UUID, CancellationToken] = {}
        self.turn_limiter = SlidingWindowLimiter(settings.rate_limit_messages_per_minute, 60)

    def busy(self, session_id: uuid.UUID) -> bool:
        lock = self._locks.get(session_id)
        return bool(lock and lock.locked())

    async def mark_interrupted(
        self, session_id: uuid.UUID, turn_id: uuid.UUID, delivered_text: str
    ) -> dict[str, Any]:
        """Voice barge-in after a turn was committed: keep only what the customer heard.

        The stored assistant reply becomes the delivered text with status `interrupted`, so the
        next turn's context never contains words that were not heard. A return quote created in
        that turn and still unconfirmed is superseded (an unheard quote must not be confirmable
        by a later "yes"); committed actions are never undone.
        """
        delivered = delivered_text.strip()
        async with self.pool.acquire() as conn, conn.transaction():
            updated = await conn.fetchval(
                "update messages set content = $3, status = 'interrupted'"
                " where session_id = $1 and turn_id = $2 and role = 'assistant' returning id",
                session_id,
                turn_id,
                delivered or "(interrupted before any reply was heard)",
            )
            pending_ids = await conn.fetch(
                "select sanitized_payload->'pending_action'->>'pending_action_id' as id"
                " from trace_events where session_id = $1 and turn_id = $2"
                " and type = 'action.pending'",
                session_id,
                turn_id,
            )
            superseded = await conn.fetch(
                "update pending_actions set status = 'superseded', updated_at = now()"
                " where session_id = $1 and status = 'pending' and id = any($2::text[])"
                " returning id",
                session_id,
                [r["id"] for r in pending_ids],
            )
            seq = await conn.fetchval(
                "select coalesce(max(seq), 0) + 1 from trace_events where turn_id = $1", turn_id
            )
            await conn.execute(
                "insert into trace_events (session_id, turn_id, seq, type, sanitized_payload)"
                " values ($1, $2, $3, 'voice.interrupted', $4::jsonb)",
                session_id,
                turn_id,
                seq,
                json.dumps(
                    {
                        "delivered_text": delivered,
                        "superseded_actions": [r["id"] for r in superseded],
                    }
                ),
            )
        return {
            "message_updated": updated is not None,
            "superseded_actions": [r["id"] for r in superseded],
        }

    def cancel_active(self, session_id: uuid.UUID, reason: str = "user_cancelled") -> bool:
        token = self._active.get(session_id)
        if token is None or token.cancelled:
            return False
        token.cancel(reason)
        return True

    async def _check_limits(self, session: SessionRecord) -> None:
        """Per-session message rate and the daily spend cap, for chat and voice alike."""
        self.turn_limiter.check(str(session.id), "messages")
        if self.settings.daily_budget_usd > 0:
            async with self.pool.acquire() as conn:
                spent = await daily_spend_usd(conn)
            if spent >= self.settings.daily_budget_usd:
                raise AppError("daily_budget_reached", BUDGET_MESSAGE, status=429)

    async def handle_turn(
        self,
        session: SessionRecord,
        text: str,
        *,
        modality: Modality = "chat",
        cancel: CancellationToken | None = None,
        sink: EventSink | None = None,
        faults: frozenset[str] = frozenset(),
    ) -> TurnResult:
        from app.agent.context import TurnCancelled, TurnContext
        from app.agent.graph import build_graph

        text = text.strip()
        if not text or len(text) > 2000:
            raise AppError("invalid_message", "Message must be 1-2000 characters.", status=422)
        lock = self._locks.setdefault(session.id, asyncio.Lock())
        if lock.locked():
            raise AppError("turn_in_progress", "Please wait for the current reply.", status=409)
        await self._check_limits(session)
        async with lock:
            turn_id = uuid.uuid4()
            seq = EventSequencer(str(session.id))
            events: list[EventEnvelope] = []

            async def emit(type_: str, payload: dict[str, Any]) -> None:
                env = seq.make(type_, payload, turn_id=str(turn_id))  # type: ignore[arg-type]
                events.append(env)
                if sink is not None:
                    await sink(env)

            cancel = cancel or CancellationToken()
            self._active[session.id] = cancel
            started = time.perf_counter()
            first_delta: list[float] = []
            inner_emit = emit

            async def emit(type_: str, payload: dict[str, Any]) -> None:  # noqa: F811
                if type_ == "response.delta" and not first_delta:
                    first_delta.append(time.perf_counter())
                await inner_emit(type_, payload)

            async with self.pool.acquire() as conn:
                history = await recent_messages(conn, session.id)
                await conn.execute(
                    "insert into messages (session_id, turn_id, role, content, modality)"
                    " values ($1, $2, 'user', $3, $4)",
                    session.id,
                    turn_id,
                    text,
                    modality,
                )
            ctx = TurnContext(
                session=session,
                turn_id=turn_id,
                modality=modality,
                now=self.clock(),
                pool=self.pool,
                settings=self.settings,
                rules=self.rules,
                llm=self.llm,
                embedder=self.embedder,
                emit=emit,
                cancel=cancel,
                faults=faults & FAULTS,
            )
            await emit(
                "turn.started",
                {"modality": modality, "faults": sorted(ctx.faults), "user_text": text},
            )
            messages = [
                ChatMessage(r["role"], r["content"]) for r in history if r["status"] != "failed"
            ] + [ChatMessage("user", text)]
            status, state = "final", {}
            graph = build_graph(ctx)
            try:
                state = await asyncio.wait_for(
                    graph.ainvoke({"messages": messages}, {"recursion_limit": 60}),
                    timeout=self.settings.turn_timeout_seconds,
                )
            except TurnCancelled:
                status = "interrupted"
                state = {"final_text": "", "outcome": "cancelled", "stream_mode": "verified"}
                await emit("turn.cancelled", {"reason": cancel.reason})
            except TimeoutError:
                status = "failed"
                state = {
                    "final_text": "Sorry, that took too long and I stopped. Nothing was "
                    "changed on your account. Please try again.",
                    "outcome": "timeout",
                    "stream_mode": "verified",
                }
                await emit(
                    "error", {"code": "TIMEOUT", "seconds": self.settings.turn_timeout_seconds}
                )
            final_text = state.get("final_text") or ""
            citations = state.get("citations") or []
            if status == "final" and final_text and not state.get("streamed"):
                # Verified chunk delivery: the reply was checked (or is a fixed system reply),
                # then sent in sentence segments. No artificial delay is added.
                for part in re.findall(r"[^.!?]+[.!?]*\s*", final_text) or [final_text]:
                    await emit("response.delta", {"text": part, "stream_mode": "verified"})
            usage = _usage(ctx.llm_calls)
            usage["total_ms"] = round((time.perf_counter() - started) * 1000, 1)
            usage["first_text_ms"] = (
                round((first_delta[0] - started) * 1000, 1) if first_delta else None
            )
            usage["tool_ms"] = round(sum(t["latency_ms"] for t in ctx.tool_log), 1)
            if status == "final":
                await emit(
                    "response.completed",
                    {
                        "text": final_text,
                        "citations": citations,
                        "stream_mode": state.get("stream_mode", "raw"),
                    },
                )
            await emit(
                "turn.completed",
                {
                    "outcome": state.get("outcome"),
                    "status": status,
                    "tool_calls": ctx.tool_calls,
                    "usage": usage,
                },
            )
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute(
                        "insert into messages (session_id, turn_id, role, content, modality,"
                        " status, citations) values ($1, $2, 'assistant', $3, $4, $5, $6::jsonb)",
                        session.id,
                        turn_id,
                        final_text or "(no reply)",
                        modality,
                        status,
                        json.dumps(citations),
                    )
                    await conn.executemany(
                        "insert into trace_events (session_id, turn_id, seq, type,"
                        " sanitized_payload, created_at) values ($1, $2, $3, $4, $5::jsonb, $6)",
                        [
                            (
                                session.id,
                                turn_id,
                                e.seq,
                                e.type,
                                json.dumps(e.payload, default=str),
                                e.timestamp,
                            )
                            for e in events
                        ],
                    )
                pending = await action_service.active_pending(conn, session.id)
            self._active.pop(session.id, None)
            return TurnResult(
                turn_id=str(turn_id),
                text=final_text,
                citations=citations,
                outcome=state.get("outcome") or "answered",
                stream_mode=state.get("stream_mode", "raw"),
                status=status,
                pending_action=pending,
                receipts=ctx.receipts,
                tickets=ctx.tickets,
                tool_calls=[
                    {k: v for k, v in t.items() if k not in ("key", "result")} for t in ctx.tool_log
                ],
                usage=usage,
                events=[e.model_dump(mode="json") for e in events],
            )


def _usage(calls: list[dict[str, Any]]) -> dict[str, Any]:
    def total(key: str) -> int | None:
        vals = [c[key] for c in calls]
        return None if any(v is None for v in vals) else sum(vals)

    costs = [c.get("cost_usd") for c in calls]
    return {
        "llm_calls": len(calls),
        "input_tokens": total("input_tokens"),
        "output_tokens": total("output_tokens"),
        "cache_read_tokens": sum(c.get("cache_read_tokens") or 0 for c in calls),
        "cache_write_tokens": sum(c.get("cache_write_tokens") or 0 for c in calls),
        "llm_latency_ms": round(sum(c["latency_ms"] for c in calls), 1),
        # Unknown if any call has no price (e.g. an unpriced fallback model): never partial.
        "cost_usd": None if any(c is None for c in costs) else round(sum(costs), 6),
        "pricing_version": calls[0].get("pricing_version") if calls else None,
    }


# --- voice adapter --------------------------------------------------------------------------

STUB_REPLY = (
    "Thanks for calling SoleStreet support. This is a test reply from the voice pipeline, "
    "so nothing I say yet comes from your account. "
    "I am going to keep talking for a little while so that you can try interrupting me. "
    "Go ahead and say something whenever you like, and I should stop speaking right away. "
    "If I keep going after you start talking, the interruption handling is not working. "
    "Once this test passes, I will be connected to the real support agent."
)

_coordinator: TurnCoordinator | None = None


def configure(coordinator: TurnCoordinator | None) -> None:
    """Install the coordinator `run_turn` uses (the voice worker does this in phase 5)."""
    global _coordinator
    _coordinator = coordinator


VOICE_LINES = {
    "expired": "Your session has expired. Please start a new session on screen.",
    "busy": "I'm still finishing your previous request. One moment, then ask me again.",
    "failed": "Sorry, something went wrong on my side and nothing was changed. "
    "You can try again or keep going in the chat.",
}


async def run_turn(
    session_id: str,
    text: str,
    *,
    modality: Modality,
    cancel: CancellationToken | None = None,
    sink: EventSink | None = None,
    chunk_delay_s: float = 0.02,
) -> AsyncIterator[str]:
    """Yield response text incrementally; stops promptly when `cancel` is triggered.

    With a configured coordinator, the whole turn runs (tools, grounding) before anything is
    yielded: speech is never taken back, so voice only speaks verified final text. Events go to
    `sink` (the worker forwards them on the LiveKit data channel). Errors become a short spoken
    line instead of an exception that would kill the call.
    """
    if _coordinator is None:
        # Phase 1 voice-transport proof only: no account data, clearly labelled as a test.
        for word in STUB_REPLY.split(" "):
            if cancel is not None and cancel.cancelled:
                return
            yield word + " "
            if chunk_delay_s:
                await asyncio.sleep(chunk_delay_s)
        return
    try:
        sid = uuid.UUID(session_id)
    except ValueError:
        yield VOICE_LINES["expired"]
        return
    async with _coordinator.pool.acquire() as conn:
        session = await load_session(conn, sid)
    if session is None or session.expires_at <= _coordinator.clock():
        yield VOICE_LINES["expired"]
        return
    try:
        result = await _coordinator.handle_turn(
            session, text, modality=modality, cancel=cancel, sink=sink
        )
    except AppError as exc:
        if exc.code in ("rate_limited", "daily_budget_reached"):
            yield exc.message  # written to be spoken
        else:
            yield VOICE_LINES["busy" if exc.code == "turn_in_progress" else "failed"]
        return
    except Exception:  # noqa: BLE001 - keep the call alive; details are in the server log
        logging.getLogger("solesupport.voice").exception("voice turn failed")
        yield VOICE_LINES["failed"]
        return
    for sentence in re.findall(r"[^.!?]+[.!?]*\s*", result.text):
        if cancel is not None and cancel.cancelled:
            return
        yield sentence
