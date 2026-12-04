"""Provider-neutral chat types used by the agent. Adapters convert to/from each SDK."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Purpose = Literal["planner", "verifier"]
ErrorKind = Literal[
    "timeout",
    "rate_limit",
    "server",
    "connection",
    "auth",
    "bad_request",
    "refusal",
    "invalid_response",
    "not_configured",
    "circuit_open",
]
RETRYABLE: frozenset[str] = frozenset({"timeout", "rate_limit", "server", "connection"})


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]  # JSON schema, additionalProperties false, all keys required


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    content: str  # JSON text
    is_error: bool = False


@dataclass
class ChatMessage:
    role: Literal["user", "assistant"]
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    # Native assistant content per provider, replayed unchanged inside a tool loop so provider
    # state (for example Claude thinking blocks) survives. Never persisted.
    provider_raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Usage:
    # input_tokens excludes cached tokens on Anthropic (uncached remainder only).
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


# Separates the byte-stable part of a system prompt (cacheable, shared across turns and
# customers) from per-turn session context. Adapters split on it or replace it with a newline.
SYSTEM_CACHE_BOUNDARY = "\n\u241e\n"


def split_system(system: str) -> tuple[str, str]:
    stable, _, dynamic = system.partition(SYSTEM_CACHE_BOUNDARY)
    return stable, dynamic


def flat_system(system: str) -> str:
    return system.replace(SYSTEM_CACHE_BOUNDARY, "\n")


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    provider: str
    model: str
    stop_reason: str | None
    latency_ms: float
    raw_content: Any = None
    attempts: list[dict[str, Any]] = field(default_factory=list)

    def as_message(self) -> ChatMessage:
        raw = {self.provider: self.raw_content} if self.raw_content is not None else {}
        return ChatMessage("assistant", self.text, list(self.tool_calls), provider_raw=raw)


class LLMError(Exception):
    def __init__(self, kind: ErrorKind, message: str, *, provider: str = "", model: str = ""):
        super().__init__(message)
        self.kind, self.provider, self.model = kind, provider, model

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE


class LLMUnavailableError(LLMError):
    """Every configured provider failed or was skipped for this call."""
