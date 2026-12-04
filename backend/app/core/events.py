"""Unified semantic event envelope shared by chat (SSE) and voice (LiveKit data channel).

See PROJECT_SPEC.md section 10.1. Both transports serialize `EventEnvelope` to the same JSON so
the browser uses one reducer.
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

VOICE_EVENTS_TOPIC = "support.events"

EventType = Literal[
    "turn.started",
    "turn.completed",
    "turn.cancelled",
    "step.started",
    "step.completed",
    "step.failed",
    "tool.started",
    "tool.completed",
    "tool.failed",
    "retry.scheduled",
    "retrieval.completed",
    "grounding.completed",
    "response.delta",
    "response.reset",
    "response.completed",
    "action.pending",
    "action.committed",
    "action.failed",
    "action.cancelled",
    "transcript.partial",
    "transcript.final",
    "voice.state",
    "voice.interrupted",
    "metrics.updated",
    "fallback",
    "error",
]

VoiceState = Literal[
    "off", "connecting", "listening", "thinking", "speaking", "interrupted", "error"
]


def utc_now() -> datetime:
    return datetime.now(UTC)


class EventEnvelope(BaseModel):
    type: EventType
    session_id: str
    turn_id: str | None = None
    generation_id: str | None = None
    seq: int
    timestamp: datetime = Field(default_factory=utc_now)
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_json(self) -> str:
        return self.model_dump_json()


class EventSequencer:
    """Assigns monotonic `seq` numbers. One instance per turn (or per voice room)."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self._counter = itertools.count(1)

    def make(
        self,
        type: EventType,
        payload: dict[str, Any] | None = None,
        *,
        turn_id: str | None = None,
        generation_id: str | None = None,
    ) -> EventEnvelope:
        return EventEnvelope(
            type=type,
            session_id=self.session_id,
            turn_id=turn_id,
            generation_id=generation_id,
            seq=next(self._counter),
            payload=payload or {},
        )
