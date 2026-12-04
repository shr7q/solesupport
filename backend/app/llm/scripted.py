"""Deterministic test adapter. Never selected from env: tests construct it explicitly."""

from __future__ import annotations

import itertools
import re
from collections.abc import Callable
from typing import Any

from app.llm.types import ChatMessage, LLMError, LLMResponse, ToolCall, ToolSpec, Usage

Step = LLMResponse | LLMError | Callable[[str, list[ChatMessage], list[ToolSpec]], Any]
_ids = itertools.count(1)


def reply(text: str = "", *calls: tuple[str, dict], tokens=(100, 20)) -> LLMResponse:
    return LLMResponse(
        text=text,
        tool_calls=[ToolCall(f"call_{next(_ids)}", n, a) for n, a in calls],
        usage=Usage(*tokens),
        provider="scripted",
        model="scripted",
        stop_reason="tool_use" if calls else "end_turn",
        latency_ms=1.0,
    )


class ScriptedChatModel:
    """Plays back a list of steps; each step is a response, an error to raise, or a callable
    (system, messages, tools) -> response. Records every request it receives."""

    def __init__(self, steps: list[Step], provider: str = "scripted", model: str = "scripted"):
        self.steps = list(steps)
        self.provider, self.model = provider, model
        self.requests: list[dict] = []

    async def complete(
        self, *, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse:
        self.requests.append({"system": system, "messages": list(messages), "tools": tools})
        if not self.steps:
            raise AssertionError(f"{self.provider}: script exhausted")
        step = self.steps.pop(0)
        if callable(step) and not isinstance(step, LLMResponse | LLMError):
            step = step(system, messages, tools)
        if isinstance(step, LLMError):
            raise step
        step.provider, step.model = self.provider, self.model
        return step

    async def stream(
        self,
        *,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        on_delta,
    ) -> LLMResponse:
        resp = await self.complete(system=system, messages=messages, tools=tools)
        for word in re.findall(r"\S+\s*", resp.text):
            await on_delta(word)
        return resp
