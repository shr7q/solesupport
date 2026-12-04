"""Generation tracking and transcript truncation for barge-in (PROJECT_SPEC.md section 11.4).

Kept free of LiveKit imports so it can be unit-tested without network or audio.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field

from app.core.cancellation import CancellationToken

_WS = re.compile(r"\s+")


@dataclass
class Generation:
    generation_id: str
    epoch: int
    started_at: float = field(default_factory=time.monotonic)
    token: CancellationToken = field(default_factory=CancellationToken)
    drafted_text: str = ""
    finished: bool = False
    turn_id: str | None = None  # coordinator turn, once it has started

    @property
    def cancelled(self) -> bool:
        return self.token.cancelled


class GenerationTracker:
    """One active generation per session. Advancing the epoch invalidates late output."""

    def __init__(self) -> None:
        self.epoch = 0
        self.active: Generation | None = None

    def begin(self) -> Generation:
        if self.active is not None and not self.active.finished:
            self.cancel_active("superseded")
        self.epoch += 1
        self.active = Generation(generation_id=str(uuid.uuid4()), epoch=self.epoch)
        return self.active

    def cancel_active(self, reason: str) -> Generation | None:
        gen = self.active
        if gen is None or gen.cancelled:
            return None
        gen.token.cancel(reason)
        self.epoch += 1
        return gen

    def is_current(self, generation_id: str) -> bool:
        return (
            self.active is not None
            and self.active.generation_id == generation_id
            and not self.active.cancelled
        )


def _norm(text: str) -> str:
    return _WS.sub(" ", text).strip()


def truncate_to_spoken(drafted: str, heard: str | None) -> str:
    """Return only the assistant text the user actually heard.

    `heard` is what the playout/transcription sync reports as delivered. We prefer the drafted
    text's own wording (it keeps punctuation the TTS sync may normalise away), cut at the last
    whole word the user heard. If the two cannot be aligned we trust `heard` because it reflects
    playback, never the unheard draft.
    """
    heard_n = _norm(heard or "")
    if not heard_n:
        return ""
    drafted_n = _norm(drafted)
    if not drafted_n:
        return heard_n

    heard_words = heard_n.split(" ")
    drafted_words = drafted_n.split(" ")

    def key(w: str) -> str:
        return re.sub(r"[^\w']", "", w).lower()

    n = 0
    while (
        n < len(heard_words)
        and n < len(drafted_words)
        and key(heard_words[n]) == key(drafted_words[n])
    ):
        n += 1

    if n == len(heard_words):
        return " ".join(drafted_words[:n])
    if n == 0:
        return heard_n
    # Partial alignment: the last heard word may be cut mid-word by playback. Keep aligned words.
    if n == len(heard_words) - 1 and key(drafted_words[n]).startswith(key(heard_words[n])):
        return " ".join(drafted_words[:n])
    return heard_n
