"""Shared turn coordinator: the single entry point chat and voice both call.

PHASE 1 STUB. `run_turn` streams a fixed multi-sentence reply so the voice transport and
barge-in can be proven before the LangGraph agent exists. Phase 3 replaces the body with the
real graph; the signature (session_id, text, modality, cancellation) is the stable contract.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal

Modality = Literal["chat", "voice"]

STUB_REPLY = (
    "Thanks for calling SoleStreet support. This is a test reply from the voice pipeline, "
    "so nothing I say yet comes from your account. "
    "I am going to keep talking for a little while so that you can try interrupting me. "
    "Go ahead and say something whenever you like, and I should stop speaking right away. "
    "If I keep going after you start talking, the interruption handling is not working. "
    "Once this test passes, I will be connected to the real support agent."
)


@dataclass
class CancellationToken:
    _event: asyncio.Event = field(default_factory=asyncio.Event)
    reason: str | None = None

    def cancel(self, reason: str) -> None:
        self.reason = reason
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


async def run_turn(
    session_id: str,
    text: str,
    *,
    modality: Modality,
    cancel: CancellationToken | None = None,
    chunk_delay_s: float = 0.02,
) -> AsyncIterator[str]:
    """Yield response text incrementally. Stops promptly when `cancel` is triggered."""
    del session_id, text, modality  # unused by the stub
    for word in STUB_REPLY.split(" "):
        if cancel is not None and cancel.cancelled:
            return
        yield word + " "
        if chunk_delay_s:
            await asyncio.sleep(chunk_delay_s)
