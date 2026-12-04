"""OpenAI fallback adapter (Chat Completions with function tools)."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

import openai

from app.llm.types import ChatMessage, LLMError, LLMResponse, ToolCall, ToolSpec, Usage, flat_system


def to_openai_messages(system: str, messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": flat_system(system)}]
    for m in messages:
        if m.role == "user":
            for r in m.tool_results:
                out.append({"role": "tool", "tool_call_id": r.call_id, "content": r.content})
            if m.text:
                out.append({"role": "user", "content": m.text})
            continue
        msg: dict[str, Any] = {"role": "assistant", "content": m.text or None}
        if m.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                }
                for c in m.tool_calls
            ]
        out.append(msg)
    return out


def to_openai_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
                "strict": True,
            },
        }
        for t in tools
    ]


def _classify(exc: Exception) -> str:
    if isinstance(exc, openai.APITimeoutError):
        return "timeout"
    if isinstance(exc, openai.RateLimitError):
        return "rate_limit"
    if isinstance(exc, openai.APIConnectionError):
        return "connection"
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return "auth"
    if isinstance(exc, openai.APIStatusError):
        return "server" if exc.status_code >= 500 else "bad_request"
    return "server"


class OpenAIChatModel:
    provider = "openai"

    def __init__(self, api_key: str, model: str, *, timeout_s: float, max_tokens: int = 4096):
        self._client = openai.AsyncOpenAI(api_key=api_key, timeout=timeout_s, max_retries=0)
        self.model = model
        self.max_tokens = max_tokens

    async def complete(
        self, *, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse:
        params: dict[str, Any] = {
            "model": self.model,
            "messages": to_openai_messages(system, messages),
            "max_completion_tokens": self.max_tokens,
        }
        if tools:
            params["tools"] = to_openai_tools(tools)
        t0 = time.perf_counter()
        try:
            resp = await self._client.chat.completions.create(**params)
        except openai.OpenAIError as exc:
            raise LLMError(
                _classify(exc), type(exc).__name__, provider=self.provider, model=self.model
            ) from exc
        latency = (time.perf_counter() - t0) * 1000
        choice = resp.choices[0]
        if choice.finish_reason == "content_filter":
            raise LLMError("refusal", "content filtered", provider=self.provider, model=self.model)
        calls: list[ToolCall] = []
        for c in choice.message.tool_calls or []:
            try:
                args = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError as exc:
                raise LLMError(
                    "invalid_response",
                    "tool arguments are not JSON",
                    provider=self.provider,
                    model=self.model,
                ) from exc
            calls.append(ToolCall(c.id, c.function.name, args))
        usage = resp.usage
        return LLMResponse(
            text=choice.message.content or "",
            tool_calls=calls,
            usage=Usage(
                usage.prompt_tokens if usage else None, usage.completion_tokens if usage else None
            ),
            provider=self.provider,
            model=resp.model or self.model,
            stop_reason=choice.finish_reason,
            latency_ms=round(latency, 1),
        )

    async def stream(
        self,
        *,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        on_delta: Callable[[str], Awaitable[None]],
    ) -> LLMResponse:
        params: dict[str, Any] = {
            "model": self.model,
            "messages": to_openai_messages(system, messages),
            "max_completion_tokens": self.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            params["tools"] = to_openai_tools(tools)
        t0 = time.perf_counter()
        text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage = None
        finish = None
        try:
            stream = await self._client.chat.completions.create(**params)
            async for chunk in stream:
                if chunk.usage:
                    usage = chunk.usage
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                finish = choice.finish_reason or finish
                d = choice.delta
                if d.content:
                    text.append(d.content)
                    await on_delta(d.content)
                for tc in d.tool_calls or []:
                    slot = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    slot["id"] = tc.id or slot["id"]
                    if tc.function:
                        slot["name"] += tc.function.name or ""
                        slot["args"] += tc.function.arguments or ""
        except openai.OpenAIError as exc:
            raise LLMError(
                _classify(exc), type(exc).__name__, provider=self.provider, model=self.model
            ) from exc
        if finish == "content_filter":
            raise LLMError("refusal", "content filtered", provider=self.provider, model=self.model)
        tool_calls = []
        for slot in (calls[i] for i in sorted(calls)):
            try:
                tool_calls.append(
                    ToolCall(slot["id"], slot["name"], json.loads(slot["args"] or "{}"))
                )
            except json.JSONDecodeError as exc:
                raise LLMError(
                    "invalid_response",
                    "tool arguments are not JSON",
                    provider=self.provider,
                    model=self.model,
                ) from exc
        return LLMResponse(
            text="".join(text),
            tool_calls=tool_calls,
            usage=Usage(
                usage.prompt_tokens if usage else None, usage.completion_tokens if usage else None
            ),
            provider=self.provider,
            model=self.model,
            stop_reason=finish,
            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
        )
