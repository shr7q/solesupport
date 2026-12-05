"""Bounded LangGraph agent (spec 8.2).

route -> confirm | decline | plan
plan  -> tools -> plan ... (model chooses tools; budgets on tool calls and iterations)
plan  -> answer (grounding gate) -> END, or one repair back to plan
Confirmation is a deterministic route: the model can prepare a quote through a tool but can
never execute an action.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agent import tools as agent_tools
from app.agent.confirm import classify_reply
from app.agent.context import TurnContext
from app.agent.prompts import build_system_prompt
from app.llm.types import ChatMessage, LLMResponse, LLMUnavailableError, ToolResult
from app.rag.verify import (
    VerificationOutcome,
    fact_numbers,
    next_step,
    numbers_in,
    verify_answer,
)
from app.services import action_service
from app.services.action_service import ActionError
from app.telemetry.pricing import get_prices
from app.telemetry.redact import prompt_snapshot, redact_text

CITATION = re.compile(r"\s*\[([A-Z]{3}-\d{3}#[a-z0-9-]+)\]")

FALLBACK_UNVERIFIED = (
    "I couldn't confirm that answer against SoleStreet's policies, so I won't guess. "
    "I can create a support ticket for a specialist, or you can rephrase the question."
)
FALLBACK_LLM = (
    "I'm having trouble reaching the assistant service right now, so I can't help with that "
    "safely at the moment. Nothing was changed on your account. Please try again shortly."
)
FALLBACK_BUDGET = (
    "I wasn't able to finish that request within my step limit, and nothing was changed on "
    "your account. Could you narrow it down, or would you like a support ticket?"
)


class AgentState(TypedDict, total=False):
    messages: list[ChatMessage]
    route: str
    iterations: int
    repairs: int
    final_text: str
    citations: list[dict[str, Any]]
    stream_mode: str
    outcome: str
    grounding: dict[str, Any]
    raw_streamed: bool
    streamed: bool


def _money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def build_graph(ctx: TurnContext):
    settings = ctx.settings

    prices = get_prices()

    async def record_llm(
        resp: LLMResponse, purpose: str, system: str, messages: list[ChatMessage], tools: list
    ) -> None:
        call = {
            "step": "llm",
            "purpose": purpose,
            "provider": resp.provider,
            "model": resp.model,
            "input_tokens": resp.usage.input_tokens,
            "output_tokens": resp.usage.output_tokens,
            "cache_read_tokens": resp.usage.cache_read_tokens,
            "cache_write_tokens": resp.usage.cache_write_tokens,
            "latency_ms": resp.latency_ms,
            "attempts": resp.attempts,
            "stop_reason": resp.stop_reason,
            "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in resp.tool_calls],
            "text_preview": redact_text(resp.text[:2000]),
            "cost_usd": prices.cost_usd(
                resp.model,
                resp.usage.input_tokens,
                resp.usage.output_tokens,
                resp.usage.cache_read_tokens,
                resp.usage.cache_write_tokens,
            ),
            "pricing_version": prices.pricing_version,
            "request": prompt_snapshot(system, messages, tools),
        }
        ctx.llm_calls.append(call)
        await ctx.emit("step.completed", call)

    async def observer(kind: str, payload: dict) -> None:
        await ctx.emit(kind, payload)

    # --- nodes ------------------------------------------------------------------------------

    async def route(state: AgentState) -> AgentState:
        user_text = state["messages"][-1].text
        async with ctx.pool.acquire() as conn:
            pending = await action_service.active_pending(conn, ctx.session.id)
        ctx.pending_action = pending
        if pending and ctx.customer_id:
            r = classify_reply(user_text)
            if r in ("confirm", "decline"):
                return {"route": r}
        return {"route": "plan", "iterations": 0, "repairs": 0}

    async def confirm(state: AgentState) -> AgentState:
        ctx.check_cancelled()
        await ctx.emit(
            "tool.started",
            {
                "tool": "initiate_return",
                "call_id": "confirmation",
                "arguments": {"pending_action_id": ctx.pending_action["pending_action_id"]},
            },
        )
        async with ctx.pool.acquire() as conn:
            try:
                receipt = await action_service.execute_return(
                    conn,
                    session_id=ctx.session.id,
                    customer_id=ctx.customer_id,
                    now=ctx.now,
                    rules=ctx.rules,
                    pending_id=ctx.pending_action["pending_action_id"],
                    contract_fault="contract_lookup" in ctx.faults,
                )
            except ActionError as exc:
                await ctx.emit(
                    "tool.failed",
                    {
                        "tool": "initiate_return",
                        "call_id": "confirmation",
                        "code": exc.code,
                        "message": exc.message,
                        "retryable": exc.retryable,
                    },
                )
                await ctx.emit("action.failed", {"code": exc.code, "data": exc.data})
                text = _action_error_text(exc)
                ctx.pending_action = await action_service.active_pending(conn, ctx.session.id)
                return {
                    "final_text": text,
                    "outcome": f"action_{exc.code.lower()}",
                    "stream_mode": "verified",
                    "citations": [],
                }
        ctx.receipts.append(receipt)
        ctx.pending_action = None
        await ctx.emit(
            "tool.completed",
            {"tool": "initiate_return", "call_id": "confirmation", "ok": True, "output": receipt},
        )
        await ctx.emit("action.committed", {"receipt": receipt})
        tax = "including tax" if receipt["includes_tax"] else "no tax was charged on this item"
        lo, hi = receipt["refund_business_days"]
        text = (
            f"Done. Return {receipt['return_id']} is open for your {receipt['product']} "
            f"(order {receipt['order_number']}). Expected refund: "
            f"{_money(receipt['expected_refund_cents'])} ({tax}), to your original payment "
            f"method about {lo}-{hi} business days after the warehouse inspects the shoes. "
            "Nothing has been refunded yet."
        )
        return {
            "final_text": text,
            "outcome": "action_committed",
            "stream_mode": "verified",
            "citations": [],
        }

    async def decline(state: AgentState) -> AgentState:
        async with ctx.pool.acquire() as conn:
            cancelled = await action_service.cancel_pending(conn, ctx.session.id, ctx.now)
        ctx.pending_action = None
        await ctx.emit("action.cancelled", {"pending_action_id": cancelled})
        return {
            "final_text": "Okay, I won't start that return. Nothing was submitted. "
            "Is there anything else I can help with?",
            "outcome": "action_cancelled",
            "stream_mode": "verified",
            "citations": [],
        }

    async def plan(state: AgentState) -> AgentState:
        ctx.check_cancelled()
        system = build_system_prompt(ctx, ctx.pending_action)
        # Raw token streaming only on safe routes: nothing policy- or action-bearing yet.
        raw_ok = not ctx.policy_retrieved and "eligibility" not in ctx.facts
        streamed = False

        async def on_delta(text: str) -> None:
            nonlocal streamed
            streamed = True
            await ctx.emit("response.delta", {"text": text, "stream_mode": "raw"})

        async def on_reset(reason: str) -> None:
            nonlocal streamed
            streamed = False
            await ctx.emit("response.reset", {"reason": reason})

        try:
            resp = await ctx.llm.complete(
                system=system,
                messages=state["messages"],
                tools=agent_tools.TOOL_SPECS,
                purpose="planner",
                observer=observer,
                on_delta=on_delta if raw_ok else None,
                on_reset=on_reset,
                simulate_primary_failure="llm_primary_unavailable" in ctx.faults,
            )
        except LLMUnavailableError as exc:
            await ctx.emit(
                "error",
                {
                    "code": "LLM_UNAVAILABLE",
                    "reason": exc.kind,
                    "attempts": getattr(exc, "attempts", []),
                },
            )
            return {
                "final_text": FALLBACK_LLM,
                "outcome": "llm_unavailable",
                "stream_mode": "verified",
                "citations": [],
            }
        await record_llm(resp, "planner", system, state["messages"], agent_tools.TOOL_SPECS)
        if streamed and resp.tool_calls:
            await on_reset("tool_call")  # preamble before a tool call is not the answer
        ctx.check_cancelled()
        return {
            "messages": [*state["messages"], resp.as_message()],
            "iterations": state.get("iterations", 0) + 1,
            "raw_streamed": streamed and not resp.tool_calls,
        }

    async def run_tools(state: AgentState) -> AgentState:
        calls = state["messages"][-1].tool_calls
        results: list[ToolResult] = []
        seen: dict[str, str] = {
            e["key"]: e["result"] for e in ctx.tool_log if "key" in e and "result" in e
        }
        exhausted = False
        for c in calls:
            key = f"{c.name}:{json.dumps(c.arguments, sort_keys=True)}"
            if ctx.tool_calls >= settings.max_tool_calls:
                exhausted = True
                results.append(
                    ToolResult(
                        c.id,
                        json.dumps(
                            {
                                "ok": False,
                                "code": "BUDGET_EXHAUSTED",
                                "message": "Tool budget for this turn is used up.",
                            }
                        ),
                        True,
                    )
                )
                continue
            if (
                key in seen
                and agent_tools.TOOLS.get(c.name)
                and not agent_tools.TOOLS[c.name].mutates
            ):
                results.append(ToolResult(c.id, seen[key]))  # identical read: reuse the result
                continue
            ctx.tool_calls += 1
            env = await agent_tools.run_tool(ctx, c.name, c.arguments, c.id)
            out = env.to_json()
            ctx.tool_log[-1].update({"key": key, "result": out})
            results.append(ToolResult(c.id, out, is_error=not env.ok))
        msgs = [*state["messages"], ChatMessage("user", tool_results=results)]
        return {"messages": msgs, "route": "exhausted" if exhausted else "plan"}

    async def answer(state: AgentState) -> AgentState:
        t0 = time.perf_counter()
        draft = state["messages"][-1].text.strip()
        cited = list(dict.fromkeys(CITATION.findall(draft)))
        facts = {**ctx.facts, "today": ctx.now.astimezone(ctx.rules.tz).date().isoformat()}
        if not draft:
            outcome = VerificationOutcome(verdict="insufficient", reason_code="empty_answer")
        elif ctx.policy_retrieved or cited:

            async def judge(prompt: str) -> str:
                system = "You are a strict verifier. Output only the requested JSON."
                msgs = [ChatMessage("user", prompt)]
                resp = await ctx.llm.complete(
                    system=system, messages=msgs, tools=[], purpose="verifier", observer=observer
                )
                await record_llm(resp, "verifier", system, msgs, [])
                return resp.text

            outcome = await verify_answer(
                question=_last_user_text(state["messages"]),
                candidate=CITATION.sub("", draft),
                cited_ids=cited,
                evidence=list(ctx.evidence.values()),
                facts=facts,
                judge=judge,
                timeout_s=settings.verifier_timeout_seconds,
                require_citation=bool(cited) or bool(numbers_in(CITATION.sub("", draft))),
            )
        else:
            stray = sorted(numbers_in(draft) - fact_numbers(facts))
            outcome = (
                VerificationOutcome(
                    verdict="insufficient",
                    reason_code="unsupported_number",
                    failed_checks=["unsupported_number:" + ",".join(stray)],
                )
                if stray
                else VerificationOutcome(verdict="supported", reason_code="no_claims")
            )
        repairs = state.get("repairs", 0)
        step = next_step(outcome, repairs)
        action_bearing = "eligibility" in ctx.facts
        mode = "verified" if (ctx.policy_retrieved or cited or action_bearing) else "raw"
        raw_streamed = bool(state.get("raw_streamed"))
        if raw_streamed and (step != "deliver" or mode != "raw"):
            await ctx.emit("response.reset", {"reason": outcome.reason_code})
            raw_streamed = False
        await ctx.emit(
            "grounding.completed",
            {
                "verdict": outcome.verdict,
                "reason_code": outcome.reason_code,
                "failed_checks": outcome.failed_checks,
                "cited": cited,
                "repairs": repairs,
                "fail_closed": outcome.fail_closed,
                "next": step,
                "stream_mode": mode,
                "claims": [c.model_dump() for c in outcome.claims],
                "verification_ms": round((time.perf_counter() - t0) * 1000, 1),
            },
        )
        if step == "deliver":
            text = re.sub(r"\s{2,}", " ", CITATION.sub("", draft)).strip()
            citations = [ctx.evidence[i].citation() for i in cited if i in ctx.evidence]
            return {
                "final_text": text,
                "citations": citations,
                "stream_mode": mode,
                "outcome": "answered",
                "grounding": outcome.model_dump(),
                "streamed": raw_streamed,
            }
        if step == "repair" and ctx.tool_calls < settings.max_tool_calls:
            unsupported = [c.claim for c in outcome.claims if not c.supported][:5]
            note = (
                f"[verification] Your previous draft was not sent because it failed a check "
                f"({outcome.reason_code}: {', '.join(outcome.failed_checks) or 'unsupported'})."
                + (
                    " Unsupported claims: " + "; ".join(f'"{c}"' for c in unsupported) + "."
                    if unsupported
                    else ""
                )
                + " Write a new reply to the customer that answers only what they asked, using"
                " only tool results and retrieved evidence. Drop any claim you cannot support,"
                " cite every policy claim with its [evidence id], and call tools if you need more"
                " information. Write it directly to the customer: do not mention drafts,"
                " corrections or checks."
            )
            return {
                "messages": [*state["messages"], ChatMessage("user", note)],
                "repairs": repairs + 1,
                "route": "repair",
                "raw_streamed": False,
            }
        return {
            "final_text": FALLBACK_UNVERIFIED,
            "citations": [],
            "stream_mode": "verified",
            "outcome": "unverified_fallback",
            "grounding": outcome.model_dump(),
        }

    async def exhausted(state: AgentState) -> AgentState:
        await ctx.emit(
            "error",
            {
                "code": "BUDGET_EXHAUSTED",
                "tool_calls": ctx.tool_calls,
                "iterations": state.get("iterations", 0),
            },
        )
        return {
            "final_text": FALLBACK_BUDGET,
            "outcome": "budget_exhausted",
            "stream_mode": "verified",
            "citations": [],
        }

    # --- edges ------------------------------------------------------------------------------

    def after_route(state: AgentState) -> str:
        return state["route"]

    def after_plan(state: AgentState) -> str:
        if state.get("outcome"):
            return END
        if state["messages"][-1].tool_calls:
            return "tools"
        return "answer"

    def after_tools(state: AgentState) -> str:
        if state.get("route") == "exhausted":
            return "exhausted"
        if state.get("iterations", 0) >= settings.max_planner_iterations:
            return "exhausted"
        return "plan"

    def after_answer(state: AgentState) -> str:
        return "plan" if state.get("route") == "repair" and not state.get("outcome") else END

    g = StateGraph(AgentState)
    for name, fn in [
        ("route", route),
        ("confirm", confirm),
        ("decline", decline),
        ("plan", plan),
        ("tools", run_tools),
        ("answer", answer),
        ("exhausted", exhausted),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "route")
    g.add_conditional_edges("route", after_route, ["confirm", "decline", "plan"])
    g.add_conditional_edges("plan", after_plan, ["tools", "answer", END])
    g.add_conditional_edges("tools", after_tools, ["plan", "exhausted"])
    g.add_conditional_edges("answer", after_answer, ["plan", END])
    g.add_edge("confirm", END)
    g.add_edge("decline", END)
    g.add_edge("exhausted", END)
    return g.compile()


def _last_user_text(messages: list[ChatMessage]) -> str:
    for m in reversed(messages):
        if m.role == "user" and m.text and not m.text.startswith("[verification]"):
            return m.text
    return ""


def _action_error_text(exc: ActionError) -> str:
    if exc.code == "QUOTE_CHANGED" and exc.data and exc.data.get("pending_action"):
        p = exc.data["pending_action"]
        return (
            "The details changed since I quoted the return, so I didn't submit it. The updated "
            f"expected refund is {_money(p['expected_refund_cents'])}"
            f"{' including tax' if p['includes_tax'] else ''}, with a "
            f"{_money(p['return_fee_cents'])} return fee. Reply yes to confirm the new quote."
        )
    return {
        "CONFIRMATION_EXPIRED": "That quote expired, so nothing was submitted. "
        "I can check the item again and give you a fresh quote.",
        "CONTRACT_LOOKUP_UNAVAILABLE": "I couldn't verify your membership agreement just now, "
        "so I didn't submit the return. Nothing was changed. "
        "You can try again in a moment, or I can create a "
        "support ticket.",
        "ACTION_CONFLICT": "There's already an open return for that item, so I didn't create "
        "another one.",
        "ITEM_NOT_ELIGIBLE": "That item is no longer eligible for an ordinary return, so "
        "nothing was submitted.",
    }.get(
        exc.code,
        "I couldn't submit that return, and nothing was changed. "
        "Would you like me to create a support ticket?",
    )
