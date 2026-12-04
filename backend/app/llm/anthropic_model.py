"""Claude adapter (Anthropic Python SDK, Messages API, client-side tools).

Notes from the current API surface:
- Recent Claude models think adaptively and reject `thinking: disabled`; depth is controlled with
  `output_config.effort`, so this adapter never sends `thinking` and sends effort only if set.
- Forced `tool_choice` is rejected on current models: tools are offered with `auto` and
  `strict: true` schemas (additionalProperties false, every property required).
- Within a tool loop the assistant `content` (including thinking blocks) is replayed unchanged.
- The server-side refusal fallback (`fallbacks: "default"`) is on by default; a final
  `stop_reason == "refusal"` is surfaced as an LLMError so the client can fall back further.
- Prompt caching: an explicit breakpoint on the fixed system block caches tools + instructions
  across turns and customers; per-turn session context follows it uncached. Tool-loop (planner)
  calls also set top-level automatic caching so the growing conversation is read back from
  cache on the next call. Calls without tools (the verifier) end in unique content, so the
  automatic breakpoint would only add the write premium; they get the system breakpoint only.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

import anthropic

from app.llm.types import (
    ChatMessage,
    LLMError,
    LLMResponse,
    ToolCall,
    ToolSpec,
    Usage,
    split_system,
)

REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def to_anthropic_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "user":
            if m.tool_results:
                blocks: list[dict[str, Any]] = [
                    {
                        "type": "tool_result",
                        "tool_use_id": r.call_id,
                        "content": r.content,
                        **({"is_error": True} if r.is_error else {}),
                    }
                    for r in m.tool_results
                ]
                if m.text:
                    blocks.append({"type": "text", "text": m.text})
                out.append({"role": "user", "content": blocks})
            else:
                out.append({"role": "user", "content": m.text})
            continue
        if "anthropic" in m.provider_raw:
            out.append({"role": "assistant", "content": m.provider_raw["anthropic"]})
            continue
        blocks = [{"type": "text", "text": m.text}] if m.text else []
        blocks += [
            {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
            for c in m.tool_calls
        ]
        out.append({"role": "assistant", "content": blocks or m.text})
    return out


def to_anthropic_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.input_schema,
            "strict": True,
        }
        for t in tools
    ]


def _classify(exc: Exception) -> str:
    if isinstance(exc, anthropic.APITimeoutError):
        return "timeout"
    if isinstance(exc, anthropic.RateLimitError):
        return "rate_limit"
    if isinstance(exc, anthropic.APIConnectionError):
        return "connection"
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "auth"
    if isinstance(exc, anthropic.APIStatusError):
        return "server" if exc.status_code >= 500 or exc.status_code == 529 else "bad_request"
    return "server"


class AnthropicChatModel:
    provider = "anthropic"

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        timeout_s: float,
        max_tokens: int = 16000,
        effort: str | None = None,
        refusal_fallback: bool = True,
    ):
        # SDK retries off: LLMClient owns retries so each attempt is visible in the trace.
        self._client = anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout_s, max_retries=0)
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self.refusal_fallback = refusal_fallback

    def _params(
        self, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> dict[str, Any]:
        stable, dynamic = split_system(system)
        blocks: list[dict[str, Any]] = [
            {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}}
        ]
        if dynamic:
            blocks.append({"type": "text", "text": dynamic})
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": blocks,
            "messages": to_anthropic_messages(messages),
        }
        if tools:
            params["tools"] = to_anthropic_tools(tools)
            params["tool_choice"] = {"type": "auto"}
            params["cache_control"] = {"type": "ephemeral"}
        if self.effort:
            params["output_config"] = {"effort": self.effort}
        if self.refusal_fallback:
            params["betas"] = [REFUSAL_FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def _error(self, exc: Exception) -> LLMError:
        return LLMError(
            _classify(exc), type(exc).__name__, provider=self.provider, model=self.model
        )

    async def complete(
        self, *, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse:
        params = self._params(system, messages, tools)
        api = self._client.beta.messages if self.refusal_fallback else self._client.messages
        t0 = time.perf_counter()
        try:
            resp = await api.create(**params)
        except anthropic.AnthropicError as exc:
            raise self._error(exc) from exc
        return self._response(resp, t0)

    async def stream(
        self,
        *,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        on_delta: Callable[[str], Awaitable[None]],
    ) -> LLMResponse:
        """Same request, streamed: text deltas are forwarded as they arrive."""
        params = self._params(system, messages, tools)
        api = self._client.beta.messages if self.refusal_fallback else self._client.messages
        t0 = time.perf_counter()
        try:
            async with api.stream(**params) as s:
                async for event in s:
                    if event.type == "text" and event.text:
                        await on_delta(event.text)
                resp = await s.get_final_message()
        except anthropic.AnthropicError as exc:
            raise self._error(exc) from exc
        return self._response(resp, t0)

    def _response(self, resp: Any, t0: float) -> LLMResponse:
        latency = (time.perf_counter() - t0) * 1000
        if resp.stop_reason == "refusal":
            raise LLMError("refusal", "model declined", provider=self.provider, model=self.model)
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [
            ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else json.loads(b.input))
            for b in resp.content
            if b.type == "tool_use"
        ]
        if resp.stop_reason == "max_tokens" and calls:
            raise LLMError(
                "invalid_response", "truncated tool call", provider=self.provider, model=self.model
            )
        return LLMResponse(
            text=text,
            tool_calls=calls,
            usage=Usage(
                resp.usage.input_tokens,
                resp.usage.output_tokens,
                cache_read_tokens=getattr(resp.usage, "cache_read_input_tokens", None) or 0,
                cache_write_tokens=getattr(resp.usage, "cache_creation_input_tokens", None) or 0,
            ),
            provider=self.provider,
            model=resp.model or self.model,
            stop_reason=resp.stop_reason,
            latency_ms=round(latency, 1),
            raw_content=list(resp.content),
        )
