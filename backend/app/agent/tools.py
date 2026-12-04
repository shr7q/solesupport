"""Model-visible tools. Each returns a typed envelope, never a raw exception.

Trusted context (verified customer, effective tier, session) is injected by the backend; the
model only supplies the arguments in each schema. Arguments are validated with Pydantic
(extra fields forbidden) before any handler runs.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.context import TurnContext
from app.llm.types import ToolSpec
from app.rag.retrieve import RetrievalScope, retrieve
from app.services import action_service, retail
from app.services.action_service import ActionError
from app.services.business_rules import ContractState
from app.services.session_service import set_active_order

OrderStatus = Literal[
    "processing",
    "shipped",
    "in_transit",
    "out_for_delivery",
    "delivered",
    "delayed",
    "lost",
    "cancelled",
]


@dataclass(frozen=True)
class Envelope:
    ok: bool
    code: str
    message: str
    data: Any = None
    retryable: bool = False

    def to_json(self) -> str:
        return json.dumps(
            {
                "ok": self.ok,
                "code": self.code,
                "retryable": self.retryable,
                "message": self.message,
                "data": self.data,
            },
            default=str,
        )


def ok(data: Any, message: str = "ok") -> Envelope:
    return Envelope(True, "OK", message, data)


def fail(code: str, message: str, *, retryable: bool = False, data: Any = None) -> Envelope:
    return Envelope(False, code, message, data, retryable)


AUTH_REQUIRED = fail(
    "AUTH_REQUIRED",
    "The customer is not verified. Ask them to verify with the on-screen demo verification "
    "dialog. Never ask for the code in the conversation.",
)


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class OrdersArgs(_Args):
    limit: int = Field(ge=1, le=10)
    status: OrderStatus | None


class OrderRefArgs(_Args):
    order_number: str = Field(pattern=r"^\s*[Ss][Ss]-\d{5}\s*$")


class PolicyArgs(_Args):
    query: str = Field(min_length=2, max_length=300)
    category: (
        Literal["returns", "refunds", "shipping", "membership", "exchanges", "warranty", "support"]
        | None
    )


class EligibilityArgs(_Args):
    item_id: str = Field(pattern=r"^\s*[Ii][Tt][Mm]-\d{3}\s*$")
    unworn_outdoors: bool | None
    undamaged: bool | None
    original_packaging: bool | None


TicketReason = Literal[
    "defect_claim",
    "damaged_on_arrival",
    "missing_package",
    "lost_package",
    "exchange_request",
    "refund_dispute",
    "policy_question",
    "customer_request",
    "other",
]


class TicketArgs(_Args):
    reason: TicketReason
    summary: str = Field(min_length=5, max_length=500)
    order_number: str | None = Field(pattern=r"^\s*[Ss][Ss]-\d{5}\s*$")
    customer_consented: bool


def _schema(props: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


NULLABLE_BOOL = {"type": ["boolean", "null"]}


def _nullable_enum(*values: str) -> dict[str, Any]:
    """Strict tool schemas reject `enum` combined with a type list; use anyOf instead."""
    return {"anyOf": [{"type": "string", "enum": list(values)}, {"type": "null"}]}


Handler = Callable[[TurnContext, Any], Awaitable[Envelope]]


@dataclass(frozen=True)
class Tool:
    spec: ToolSpec
    args: type[_Args]
    handler: Handler
    mutates: bool = False


# --- handlers -------------------------------------------------------------------------------


async def verify_identity(ctx: TurnContext, _: NoArgs) -> Envelope:
    if ctx.session.verified:
        return ok({"verified": True, "customer_name": ctx.session.demo_display_name})
    return Envelope(False, "AUTH_REQUIRED", AUTH_REQUIRED.message, {"verified": False})


async def get_membership(ctx: TurnContext, _: NoArgs) -> Envelope:
    if not ctx.customer_id:
        return AUTH_REQUIRED
    async with ctx.pool.acquire() as conn:
        m = await conn.fetchrow(
            "select id, tier, subscription_status from memberships where customer_id = $1",
            ctx.customer_id,
        )
    if m is None:
        return fail("NOT_FOUND", "No membership record.")
    data = {
        "membership_id": m["id"],
        "subscription_tier": m["tier"],
        "subscription_status": m["subscription_status"],
    }
    ctx.facts["membership"] = data
    return ok(data)


async def check_contract_status(ctx: TurnContext, _: NoArgs) -> Envelope:
    if not ctx.customer_id:
        return AUTH_REQUIRED
    async with ctx.pool.acquire() as conn:
        m, tier = await action_service.resolve_tier(
            conn, ctx.customer_id, ctx.now, contract_fault="contract_lookup" in ctx.faults
        )
    if tier.contract_state == ContractState.unknown:
        ctx.facts["contract"] = {"contract_state": "unknown"}
        return fail(
            "CONTRACT_LOOKUP_UNAVAILABLE",
            "Membership agreement could not be verified. Do not apply or deny premium benefits; "
            "offer to retry or escalate.",
            retryable=True,
        )
    data = {
        "contract_id": m.contract_id if m else None,
        "contract_status": m.contract_status if m else None,
        "valid_from": m.contract_starts_at.date().isoformat()
        if m and m.contract_starts_at
        else None,
        "valid_until": m.contract_ends_at.date().isoformat() if m and m.contract_ends_at else None,
        "contract_state": tier.contract_state.value,
        "subscription_tier": tier.subscription_tier.value,
        "effective_tier": tier.effective_tier.value if tier.effective_tier else None,
        "reason": tier.reason_code,
    }
    ctx.facts["contract"] = data
    return ok(data)


async def get_customer_orders(ctx: TurnContext, a: OrdersArgs) -> Envelope:
    if not ctx.customer_id:
        return AUTH_REQUIRED
    async with ctx.pool.acquire() as conn:
        orders = await retail.list_orders(conn, ctx.customer_id, limit=a.limit, status=a.status)
    ctx.facts["orders"] = orders
    return ok({"orders": orders, "count": len(orders)})


async def get_order_details(ctx: TurnContext, a: OrderRefArgs) -> Envelope:
    if not ctx.customer_id:
        return AUTH_REQUIRED
    async with ctx.pool.acquire() as conn:
        order = await retail.get_owned_order(conn, ctx.customer_id, a.order_number)
        if order is None:
            return fail("NOT_FOUND", "No order with that number on this account.")
        await set_active_order(conn, ctx.session.id, order["order_id"])
    order = {k: v for k, v in order.items() if k != "order_id"}
    ctx.facts.setdefault("order_details", {})[order["order_number"]] = order
    return ok(order)


async def track_shipment(ctx: TurnContext, a: OrderRefArgs) -> Envelope:
    if not ctx.customer_id:
        return AUTH_REQUIRED
    async with ctx.pool.acquire() as conn:
        order = await retail.get_owned_order(conn, ctx.customer_id, a.order_number)
        if order is None:
            return fail("NOT_FOUND", "No order with that number on this account.")
        shipment = await retail.get_shipment(conn, order["order_id"])
        await set_active_order(conn, ctx.session.id, order["order_id"])
    if shipment is None:
        return fail("NOT_FOUND", "No shipment record for this order.")
    data = {"order_number": order["order_number"], **shipment}
    if not shipment["eta_available"]:
        data["eta_note"] = "The carrier has not provided an estimate. Say it is unavailable."
    ctx.facts.setdefault("shipments", {})[order["order_number"]] = data
    return ok(data)


async def retrieve_support_policy(ctx: TurnContext, a: PolicyArgs) -> Envelope:
    # Access scope comes from trusted state only: unverified -> public documents.
    tier = None
    if ctx.customer_id:
        async with ctx.pool.acquire() as conn:
            _, res = await action_service.resolve_tier(
                conn, ctx.customer_id, ctx.now, contract_fault="contract_lookup" in ctx.faults
            )
        tier = res.effective_tier  # None when the contract state is unknown
    if "policy_retrieval" in ctx.faults:
        return fail("POLICY_UNAVAILABLE", "Policy search is unavailable.", retryable=True)
    query = a.query if a.category is None else f"{a.category}: {a.query}"
    async with ctx.pool.acquire() as conn:
        result = await retrieve(
            conn,
            query,
            RetrievalScope(tier, ctx.now.astimezone(ctx.rules.tz).date()),
            ctx.embedder,
            top_k=ctx.settings.retrieval_top_k,
            token_budget=ctx.settings.retrieval_token_budget,
        )
    for e in result.evidence:
        ctx.evidence[e.evidence_id] = e
    ctx.policy_retrieved = True
    await ctx.emit(
        "retrieval.completed",
        {
            "query": result.query,
            "scope_tier": result.scope_tier,
            "mode": result.mode,
            "timings_ms": result.timings_ms,
            "embedding_model": result.embedding_model,
            "results": [
                {
                    **e.citation(),
                    "dense_rank": e.dense_rank,
                    "dense_similarity": e.dense_similarity,
                    "lexical_rank": e.lexical_rank,
                    "lexical_score": e.lexical_score,
                    "rrf_score": e.rrf_score,
                }
                for e in result.evidence
            ],
        },
    )
    if not result.evidence:
        return fail("POLICY_INSUFFICIENT", "No applicable policy found. Do not guess.")
    return ok(
        {
            "applies_to_tier": result.scope_tier or "public (not verified)",
            "evidence": [
                {
                    "evidence_id": e.evidence_id,
                    "title": e.title,
                    "section": e.section,
                    "text": e.content,
                }
                for e in result.evidence
            ],
            "instruction": "Cite evidence ids in square brackets, e.g. [RET-002#return-window].",
        }
    )


async def check_return_eligibility(ctx: TurnContext, a: EligibilityArgs) -> Envelope:
    if not ctx.customer_id:
        return AUTH_REQUIRED
    flags = [a.unworn_outdoors, a.undamaged, a.original_packaging]
    attested = False if False in flags else (None if None in flags else True)
    async with ctx.pool.acquire() as conn:
        try:
            out = await action_service.prepare_return_quote(
                conn,
                session_id=ctx.session.id,
                customer_id=ctx.customer_id,
                item_id=a.item_id,
                condition_attested=attested,
                now=ctx.now,
                rules=ctx.rules,
                contract_fault="contract_lookup" in ctx.faults,
            )
        except ActionError as exc:
            return fail(exc.code, exc.message, retryable=exc.retryable)
    e = out.eligibility
    data: dict[str, Any] = {
        "item_id": out.item.item_id,
        "order_number": out.item.order_number,
        "product": out.item.product,
        "decision": e.decision,
        "reason_codes": e.reason_codes,
        "effective_tier": e.effective_tier.value if e.effective_tier else None,
        "standard_rules_applied_because": out.tier.reason_code,
        "window_days": e.window_days,
        "days_since_delivery": e.elapsed_days,
        "last_eligible_day": e.deadline.isoformat() if e.deadline else None,
        "days_remaining": e.days_remaining,
        "policy_version": e.policy_version,
    }
    if e.quote and e.decision in ("eligible", "needs_attestation"):
        q = e.quote
        data["quote"] = {
            "expected_refund_cents": q.expected_refund_cents,
            "return_fee_cents": q.return_fee_cents,
            "includes_tax": q.includes_tax,
            "tax_cents": q.tax_cents,
            "refund_business_days_after_inspection": list(q.refund_business_days),
            "outbound_shipping_refunded": q.outbound_shipping_refunded,
        }
    ctx.facts.setdefault("eligibility", {})[out.item.item_id] = data
    if e.decision == "unavailable":
        return fail(
            "CONTRACT_LOOKUP_UNAVAILABLE",
            "Membership agreement could not be verified; no return can be started now.",
            retryable=True,
            data=data,
        )
    if e.decision == "needs_attestation":
        return fail(
            "CONDITION_UNCONFIRMED",
            "Ask the customer to confirm the shoes are unworn outdoors, undamaged and in "
            "the original packaging, then call this tool again.",
            data=data,
        )
    if out.pending:
        ctx.pending_action = out.pending
        data["pending_action_id"] = out.pending["pending_action_id"]
        data["confirmation_expires_at"] = out.pending["expires_at"]
        await ctx.emit(
            "action.pending", {"pending_action": out.pending, "superseded": out.superseded}
        )
        return ok(
            data,
            "Eligible. Summarize the quote and ask the customer to confirm "
            "explicitly. You cannot start the return yourself.",
        )
    return Envelope(
        True,
        e.reason_codes[0] if e.reason_codes else "INELIGIBLE",
        "Not eligible for an ordinary return.",
        data,
    )


async def escalate_to_human(ctx: TurnContext, a: TicketArgs) -> Envelope:
    if not a.customer_consented:
        return fail(
            "CONFIRMATION_REQUIRED", "Ask the customer whether they want a support ticket first."
        )
    order_id = None
    priority = "normal"
    async with ctx.pool.acquire() as conn:
        if a.order_number:
            if not ctx.customer_id:
                return AUTH_REQUIRED
            order = await retail.get_owned_order(conn, ctx.customer_id, a.order_number)
            if order is None:
                return fail("NOT_FOUND", "No order with that number on this account.")
            order_id = order["order_id"]
        if ctx.customer_id:
            _, tier = await action_service.resolve_tier(conn, ctx.customer_id, ctx.now)
            if tier.effective_tier and ctx.rules.tier(tier.effective_tier).priority_support:
                priority = "high"
        key = hashlib.sha256(
            f"{ctx.session.id}|{a.reason}|{order_id}|{ctx.turn_id}".encode()
        ).hexdigest()[:32]
        ticket = await action_service.create_ticket(
            conn,
            session_id=ctx.session.id,
            customer_id=ctx.customer_id,
            order_id=order_id,
            reason=a.reason,
            summary=a.summary,
            priority=priority,
            idempotency_key=f"tck:{key}",
        )
    ctx.tickets.append(ticket)
    ctx.facts.setdefault("tickets", []).append(ticket)
    return ok(ticket, "Ticket created. It is reviewed later by a specialist, not a live transfer.")


# --- registry -------------------------------------------------------------------------------

_ORDER_REF = {"type": "string", "description": "Public order number: SS- followed by five digits."}

TOOLS: dict[str, Tool] = {
    t.spec.name: t
    for t in [
        Tool(
            ToolSpec(
                "verify_identity",
                "Check whether the customer has verified with the demo verification "
                "dialog. Verification itself happens only in the UI.",
                _schema({}),
            ),
            NoArgs,
            verify_identity,
        ),
        Tool(
            ToolSpec(
                "get_membership",
                "Subscription tier and status. Requires a verified customer.",
                _schema({}),
            ),
            NoArgs,
            get_membership,
        ),
        Tool(
            ToolSpec(
                "check_contract_status",
                "Membership agreement (contract) status, validity dates and the effective "
                "tier the rules will use. Requires a verified customer.",
                _schema({}),
            ),
            NoArgs,
            check_contract_status,
        ),
        Tool(
            ToolSpec(
                "get_customer_orders",
                "List the verified customer's recent orders with item ids.",
                _schema(
                    {
                        # Strict tool schemas reject minimum/maximum; the range is enforced by the
                        # Pydantic args model (ge=1, le=10) and stated for the model here.
                        "limit": {"type": "integer", "description": "How many orders, 1 to 10."},
                        "status": _nullable_enum(
                            "processing",
                            "shipped",
                            "in_transit",
                            "out_for_delivery",
                            "delivered",
                            "delayed",
                            "lost",
                            "cancelled",
                        ),
                    }
                ),
            ),
            OrdersArgs,
            get_customer_orders,
        ),
        Tool(
            ToolSpec(
                "get_order_details",
                "Line items, prices paid, tax and delivery date for one of the verified "
                "customer's orders.",
                _schema({"order_number": _ORDER_REF}),
            ),
            OrderRefArgs,
            get_order_details,
        ),
        Tool(
            ToolSpec(
                "track_shipment",
                "Carrier status, events and estimated delivery for one of the verified "
                "customer's orders. The estimate may be unavailable.",
                _schema({"order_number": _ORDER_REF}),
            ),
            OrderRefArgs,
            track_shipment,
        ),
        Tool(
            ToolSpec(
                "retrieve_support_policy",
                "Search SoleStreet policies. Returns evidence passages with ids to cite. "
                "Access to member-only documents is decided by the server.",
                _schema(
                    {
                        "query": {"type": "string"},
                        "category": _nullable_enum(
                            "returns",
                            "refunds",
                            "shipping",
                            "membership",
                            "exchanges",
                            "warranty",
                            "support",
                        ),
                    }
                ),
            ),
            PolicyArgs,
            retrieve_support_policy,
        ),
        Tool(
            ToolSpec(
                "check_return_eligibility",
                "Deterministic ordinary-return check for one item (subscription tier, "
                "contract status, window, exclusions, condition) and refund quote. Pass "
                "the customer's condition statements (true/false), or null if not yet "
                "stated. If eligible it records a quote that the customer must confirm.",
                _schema(
                    {
                        "item_id": {
                            "type": "string",
                            "description": "Item id: ITM- followed by three digits.",
                        },
                        # Real-run finding: without descriptions the model sometimes sent
                        # unworn_outdoors=false for "unworn". Spell out the polarity.
                        "unworn_outdoors": {
                            **NULLABLE_BOOL,
                            "description": "true if the customer says the shoes are unworn or "
                            "were only tried on indoors; false only if they say they wore them "
                            "outside; null if not stated.",
                        },
                        "undamaged": {
                            **NULLABLE_BOOL,
                            "description": "true if the customer says there is no damage; "
                            "false if they report damage; null if not stated.",
                        },
                        "original_packaging": {
                            **NULLABLE_BOOL,
                            "description": "true if they still have the original box; false "
                            "if not; null if not stated.",
                        },
                    }
                ),
            ),
            EligibilityArgs,
            check_return_eligibility,
            mutates=True,
        ),
        Tool(
            ToolSpec(
                "escalate_to_human",
                "Create a simulated support ticket for a specialist (not a live "
                "transfer). Only after the customer agrees, or asks for a human.",
                _schema(
                    {
                        "reason": {"type": "string", "enum": list(TicketReason.__args__)},
                        "summary": {
                            "type": "string",
                            "description": "Short neutral summary, no secrets.",
                        },
                        "order_number": {"type": ["string", "null"]},
                        "customer_consented": {"type": "boolean"},
                    }
                ),
            ),
            TicketArgs,
            escalate_to_human,
            mutates=True,
        ),
    ]
}

TOOL_SPECS: list[ToolSpec] = [t.spec for t in TOOLS.values()]


def _redact(value: Any) -> Any:
    text = json.dumps(value, default=str)
    return json.loads(text) if len(text) <= 4000 else {"truncated": True, "chars": len(text)}


async def run_tool(
    ctx: TurnContext, name: str, arguments: dict[str, Any], call_id: str
) -> Envelope:
    """Validate, execute with lifecycle events, and never raise."""
    tool = TOOLS.get(name)
    await ctx.emit(
        "tool.started", {"tool": name, "call_id": call_id, "arguments": _redact(arguments)}
    )
    t0 = time.perf_counter()
    if tool is None:
        env = fail("UNKNOWN_TOOL", f"No tool named {name}.")
    else:
        try:
            args = tool.args.model_validate(arguments)
        except ValidationError as exc:
            env = fail(
                "INVALID_ARGUMENTS",
                "Arguments failed validation: "
                + "; ".join(
                    f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5]
                ),
            )
        else:
            try:
                ctx.check_cancelled()
                env = await tool.handler(ctx, args)
            except Exception as exc:  # noqa: BLE001 - tools never leak raw exceptions
                if type(exc).__name__ == "TurnCancelled":
                    raise
                env = fail("INTERNAL_ERROR", "The tool failed unexpectedly.", retryable=True)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    entry = {"tool": name, "call_id": call_id, "ok": env.ok, "code": env.code, "latency_ms": ms}
    ctx.tool_log.append(entry)
    await ctx.emit(
        "tool.completed" if env.ok else "tool.failed",
        {**entry, "retryable": env.retryable, "message": env.message, "output": _redact(env.data)},
    )
    return env
