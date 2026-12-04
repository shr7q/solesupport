"""Per-turn trusted context. Built by the backend from the authenticated session; the model can
read results derived from it but can never set identity, tier or authorization."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import asyncpg

from app.config import Settings
from app.core.cancellation import CancellationToken
from app.llm.client import LLMClient
from app.rag.embed import EmbeddingClient
from app.rag.retrieve import Evidence
from app.services.policy_config import PolicyRules
from app.services.session_service import SessionRecord

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass
class TurnContext:
    session: SessionRecord
    turn_id: uuid.UUID
    modality: str
    now: datetime
    pool: asyncpg.Pool
    settings: Settings
    rules: PolicyRules
    llm: LLMClient
    embedder: EmbeddingClient
    emit: Emit
    cancel: CancellationToken
    faults: frozenset[str] = frozenset()  # simulated tool failures (demo failure injection)

    # Facts gathered this turn (typed tool outputs), used for grounding checks.
    facts: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    policy_retrieved: bool = False
    tool_calls: int = 0
    tool_log: list[dict[str, Any]] = field(default_factory=list)
    llm_calls: list[dict[str, Any]] = field(default_factory=list)
    pending_action: dict[str, Any] | None = None
    receipts: list[dict[str, Any]] = field(default_factory=list)
    tickets: list[dict[str, Any]] = field(default_factory=list)

    @property
    def customer_id(self) -> str | None:
        return self.session.verified_customer_id

    def check_cancelled(self) -> None:
        if self.cancel.cancelled:
            raise TurnCancelled(self.cancel.reason or "cancelled")


class TurnCancelled(Exception):
    pass
