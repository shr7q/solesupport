"""LLMClient: primary provider with bounded retries and backoff, a circuit breaker per provider,
and fallback to the secondary provider. Every attempt is recorded for the trace."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

from app.config import Settings
from app.llm.circuit_breaker import CircuitBreaker
from app.llm.types import ChatMessage, LLMError, LLMResponse, LLMUnavailableError, Purpose, ToolSpec

log = logging.getLogger("solesupport.llm")


class ChatModel(Protocol):
    provider: str
    model: str

    async def complete(
        self, *, system: str, messages: list[ChatMessage], tools: list[ToolSpec]
    ) -> LLMResponse: ...


# Called before each retry/fallback so the coordinator can emit live trace events.
Observer = Callable[[str, dict], Awaitable[None]]


class LLMClient:
    def __init__(
        self,
        primary: ChatModel | None,
        fallback: ChatModel | None = None,
        *,
        primary_fast: ChatModel | None = None,
        fallback_fast: ChatModel | None = None,
        max_attempts: int = 2,
        backoff_s: float = 0.5,
        breaker_threshold: int = 3,
        breaker_cooldown_s: float = 30.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.primary, self.fallback = primary, fallback
        self.primary_fast = primary_fast or primary
        self.fallback_fast = fallback_fast or fallback
        self.max_attempts = max_attempts
        self.backoff_s = backoff_s
        self._sleep = sleep
        self.breakers: dict[str, CircuitBreaker] = {}
        self._breaker_args = (breaker_threshold, breaker_cooldown_s)

    @property
    def configured(self) -> bool:
        return self.primary is not None or self.fallback is not None

    def breaker(self, key: str) -> CircuitBreaker:
        """One breaker per provider:model, so a backup model from the same provider is still
        tried when the primary model's breaker is open."""
        if key not in self.breakers:
            self.breakers[key] = CircuitBreaker(*self._breaker_args)
        return self.breakers[key]

    async def complete(
        self,
        *,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        purpose: Purpose = "planner",
        observer: Observer | None = None,
        on_delta: Callable[[str], Awaitable[None]] | None = None,
        on_reset: Callable[[str], Awaitable[None]] | None = None,
        simulate_primary_failure: bool = False,
    ) -> LLMResponse:
        """With `on_delta`, models that support streaming forward text deltas live. If an
        attempt fails after emitting text, `on_reset` is called so the UI drops that text.

        `simulate_primary_failure` (demo failure injection) fails every attempt on the first
        model in the chain without contacting the provider, so the real retry and fallback path
        runs. It never touches the shared circuit breakers, which protect every visitor."""
        chain = (
            [self.primary_fast, self.fallback_fast]
            if purpose == "verifier"
            else [self.primary, self.fallback]
        )
        attempts: list[dict] = []
        last: LLMError | None = None
        simulated = False
        for idx, model in enumerate(m for m in chain if m is not None):
            if idx > 0 and observer:
                reason = "simulated_outage" if simulated else (last.kind if last else "unknown")
                await observer(
                    "fallback",
                    {"to_provider": model.provider, "to_model": model.model, "reason": reason},
                )
            if idx == 0 and simulate_primary_failure:
                simulated = True
                last = LLMError("server", "simulated outage", provider=model.provider)
                for attempt in range(1, self.max_attempts + 1):
                    attempts.append(self._attempt(model, "error", "simulated_outage", 0.0))
                    if attempt < self.max_attempts:
                        delay = self.backoff_s * 2 ** (attempt - 1)
                        if observer:
                            await observer(
                                "retry.scheduled",
                                {
                                    "provider": model.provider,
                                    "attempt": attempt + 1,
                                    "delay_ms": round(delay * 1000),
                                    "reason": "simulated_outage",
                                },
                            )
                        await self._sleep(delay)
                continue
            breaker = self.breaker(f"{model.provider}:{model.model}")
            if not breaker.allow():
                attempts.append(self._attempt(model, "skipped", "circuit_open", 0.0))
                last = LLMError("circuit_open", "circuit open", provider=model.provider)
                continue
            for attempt in range(1, self.max_attempts + 1):
                t0 = time.perf_counter()
                emitted = False

                async def forward(text: str) -> None:
                    nonlocal emitted
                    emitted = True
                    await on_delta(text)  # type: ignore[misc]

                try:
                    if on_delta is not None and hasattr(model, "stream"):
                        resp = await model.stream(
                            system=system, messages=messages, tools=tools, on_delta=forward
                        )
                    else:
                        resp = await model.complete(system=system, messages=messages, tools=tools)
                except LLMError as exc:
                    if emitted and on_reset is not None:
                        await on_reset("provider_error")
                    ms = (time.perf_counter() - t0) * 1000
                    attempts.append(self._attempt(model, "error", exc.kind, ms))
                    last = exc
                    if exc.retryable and attempt < self.max_attempts:
                        delay = self.backoff_s * 2 ** (attempt - 1) * (1 + random.random() / 4)
                        if observer:
                            await observer(
                                "retry.scheduled",
                                {
                                    "provider": model.provider,
                                    "attempt": attempt + 1,
                                    "delay_ms": round(delay * 1000),
                                    "reason": exc.kind,
                                },
                            )
                        await self._sleep(delay)
                        continue
                    breaker.record_failure()
                    break
                breaker.record_success()
                attempts.append(self._attempt(model, "ok", None, resp.latency_ms))
                resp.attempts = attempts
                return resp
        log.warning("all LLM providers failed: %s", [a["error"] for a in attempts])
        err = LLMUnavailableError(last.kind if last else "not_configured", "no provider available")
        err.attempts = attempts  # type: ignore[attr-defined]
        raise err

    @staticmethod
    def _attempt(model: ChatModel, outcome: str, error: str | None, ms: float) -> dict:
        return {
            "provider": model.provider,
            "model": model.model,
            "outcome": outcome,
            "error": error,
            "latency_ms": round(ms, 1),
        }


def make_llm_client(settings: Settings) -> LLMClient:
    """Build from env. Providers without a key or model are left out (no placeholder model)."""
    from app.llm.anthropic_model import AnthropicChatModel
    from app.llm.openai_model import OpenAIChatModel

    def build(provider: str, model: str | None, effort: str | None):
        if not model:
            return None
        timeout = settings.llm_timeout_seconds
        if provider == "anthropic" and settings.anthropic_api_key:
            return AnthropicChatModel(
                settings.anthropic_api_key.get_secret_value(),
                model,
                timeout_s=timeout,
                effort=effort,
                refusal_fallback=settings.anthropic_refusal_fallback,
            )
        if provider == "openai" and settings.openai_api_key:
            return OpenAIChatModel(
                settings.openai_api_key.get_secret_value(), model, timeout_s=timeout
            )
        return None

    p = settings.llm_primary_provider
    f = settings.llm_fallback_provider
    return LLMClient(
        build(p, settings.llm_primary_model, settings.llm_effort),
        build(f, settings.llm_fallback_model, None),
        primary_fast=build(p, settings.llm_fast_model, settings.llm_fast_effort),
        fallback_fast=build(f, settings.llm_fallback_model, None),
        max_attempts=settings.llm_max_attempts,
        breaker_threshold=settings.circuit_breaker_threshold,
        breaker_cooldown_s=settings.circuit_breaker_cooldown_seconds,
    )
