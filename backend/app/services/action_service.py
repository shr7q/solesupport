"""Quotes, confirmation and execution of simulated actions (spec 8.4).

pending -> committed, or pending -> cancelled / expired / superseded. A quote binds the exact
item, amount, fee, tier and policy version to the session with a hash and an expiry. Execution
re-checks everything inside one transaction with row locks; the pending action's idempotency
key is the return's unique key, so a duplicate or concurrent confirmation returns the same
receipt and never a second return.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import asyncpg

from app.services import retail
from app.services.business_rules import (
    MembershipFacts,
    ReturnEligibility,
    TierResolution,
    check_return_eligibility,
    resolve_effective_tier,
)
from app.services.policy_config import PolicyRules, Tier


@dataclass
class ActionError(Exception):
    code: str
    message: str
    retryable: bool = False
    data: dict[str, Any] | None = None

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


@dataclass
class QuoteOutcome:
    eligibility: ReturnEligibility
    item: retail.OwnedItem
    tier: TierResolution
    pending: dict[str, Any] | None = None
    superseded: list[str] = field(default_factory=list)


def canonical(payload: dict[str, Any]) -> tuple[str, str]:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return text, hashlib.sha256(text.encode()).hexdigest()


async def resolve_tier(
    conn: asyncpg.Connection, customer_id: str, now: datetime, *, contract_fault: bool = False
) -> tuple[retail.MembershipRecord | None, TierResolution]:
    try:
        m = await retail.get_membership(conn, customer_id, contract_fault=contract_fault)
    except retail.ContractLookupError:
        tier = await conn.fetchval(
            "select tier from memberships where customer_id = $1", customer_id
        )
        facts = MembershipFacts(Tier(tier), "active", lookup_failed=True)
        return None, resolve_effective_tier(facts, now)
    if m is None:
        facts = MembershipFacts(Tier.standard, "active")
        return None, resolve_effective_tier(facts, now)
    return m, resolve_effective_tier(m.facts(), now)


def _quote_payload(
    customer_id: str, item: retail.OwnedItem, e: ReturnEligibility
) -> dict[str, Any]:
    q = e.quote
    assert q is not None and e.effective_tier is not None
    return {
        "action_type": "return",
        "customer_id": customer_id,
        "order_item_id": item.item_id,
        "order_number": item.order_number,
        "product": item.product,
        "size": item.size,
        "quantity": q.quantity,
        "item_subtotal_cents": q.item_subtotal_cents,
        "tax_cents": q.tax_cents,
        "includes_tax": q.includes_tax,
        "return_fee_cents": q.return_fee_cents,
        "expected_refund_cents": q.expected_refund_cents,
        "refund_business_days": list(q.refund_business_days),
        "effective_tier": e.effective_tier.value,
        "policy_version": e.policy_version,
        "deadline": e.deadline.isoformat() if e.deadline else None,
        "condition_attested": True,
    }


async def _insert_pending(
    conn: asyncpg.Connection,
    session_id: uuid.UUID,
    customer_id: str,
    payload: dict[str, Any],
    now: datetime,
    rules: PolicyRules,
) -> dict[str, Any]:
    text, digest = canonical(payload)
    row = await conn.fetchrow(
        "insert into pending_actions (session_id, customer_id, action_type, canonical_payload,"
        " payload_hash, status, expires_at, idempotency_key, created_at, updated_at)"
        " values ($1, $2, 'return', $3::jsonb, $4, 'pending', $5, $6, $7, $7)"
        " returning id, expires_at",
        session_id,
        customer_id,
        text,
        digest,
        now + timedelta(seconds=rules.confirmation_ttl_seconds),
        f"act:{uuid.uuid4()}",
        now,
    )
    return {"pending_action_id": row["id"], "expires_at": row["expires_at"].isoformat(), **payload}


async def _supersede_active(
    conn: asyncpg.Connection, session_id: uuid.UUID, now: datetime
) -> list[str]:
    rows = await conn.fetch(
        "update pending_actions set status = 'superseded', updated_at = $2"
        " where session_id = $1 and status = 'pending' returning id",
        session_id,
        now,
    )
    return [r["id"] for r in rows]


async def prepare_return_quote(
    conn: asyncpg.Connection,
    *,
    session_id: uuid.UUID,
    customer_id: str,
    item_id: str,
    condition_attested: bool | None,
    now: datetime,
    rules: PolicyRules,
    contract_fault: bool = False,
) -> QuoteOutcome:
    """Deterministic eligibility. If eligible (and attested), create the one active pending
    action for the session, superseding any earlier unconfirmed quote."""
    item = await retail.get_owned_item(conn, customer_id, item_id)
    if item is None:
        raise ActionError("NOT_FOUND", "No matching item on this account.")
    _, tier = await resolve_tier(conn, customer_id, now, contract_fault=contract_fault)
    e = check_return_eligibility(
        item.facts, tier, now=now, rules=rules, condition_attested=condition_attested
    )
    out = QuoteOutcome(e, item, tier)
    if e.eligible:
        async with conn.transaction():
            out.superseded = await _supersede_active(conn, session_id, now)
            out.pending = await _insert_pending(
                conn, session_id, customer_id, _quote_payload(customer_id, item, e), now, rules
            )
    return out


async def active_pending(conn: asyncpg.Connection, session_id: uuid.UUID) -> dict[str, Any] | None:
    r = await conn.fetchrow(
        "select id, canonical_payload, expires_at from pending_actions"
        " where session_id = $1 and status = 'pending'",
        session_id,
    )
    if r is None:
        return None
    payload = r["canonical_payload"]
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    return {"pending_action_id": r["id"], "expires_at": r["expires_at"].isoformat(), **payload}


async def cancel_pending(
    conn: asyncpg.Connection, session_id: uuid.UUID, now: datetime, pending_id: str | None = None
) -> str | None:
    return await conn.fetchval(
        "update pending_actions set status = 'cancelled', updated_at = $3"
        " where session_id = $1 and status = 'pending' and ($2::text is null or id = $2)"
        " returning id",
        session_id,
        pending_id,
        now,
    )


async def execute_return(
    conn: asyncpg.Connection,
    *,
    session_id: uuid.UUID,
    customer_id: str,
    now: datetime,
    rules: PolicyRules,
    pending_id: str | None = None,
    contract_fault: bool = False,
) -> dict[str, Any]:
    """Confirm and execute the session's pending return. Raises ActionError on any refusal; state
    changes that must survive a refusal (expired, superseded, new quote) are committed first."""
    async with conn.transaction():
        receipt, error = await _execute_locked(
            conn, session_id, customer_id, now, rules, pending_id, contract_fault
        )
    if error is not None:
        raise error
    assert receipt is not None
    return receipt


async def _execute_locked(conn, session_id, customer_id, now, rules, pending_id, contract_fault):
    # Without an explicit id, take the newest pending-or-committed action: under READ COMMITTED a
    # concurrent confirmation that waited on the lock then sees the committed row and returns the
    # same receipt instead of "nothing to confirm".
    p = await conn.fetchrow(
        "select * from pending_actions where session_id = $1"
        " and (($2::text is null and status in ('pending', 'committed')) or id = $2)"
        " order by created_at desc limit 1 for update",
        session_id,
        pending_id,
    )
    if p is None:
        return None, ActionError(
            "CONFIRMATION_REQUIRED", "There is no return waiting for confirmation."
        )
    if p["customer_id"] != customer_id:
        return None, ActionError("NOT_FOUND", "No matching action for this session.")
    if p["status"] == "committed":
        return {**json.loads(p["result"]), "duplicate": True}, None
    if p["status"] != "pending":
        code = {"expired": "CONFIRMATION_EXPIRED", "superseded": "QUOTE_CHANGED"}.get(
            p["status"], "CANCELLED"
        )
        return None, ActionError(code, f"That quote is {p['status']}. Please request a new one.")
    if p["expires_at"] <= now:
        await conn.execute(
            "update pending_actions set status = 'expired', updated_at = $2 where id = $1",
            p["id"],
            now,
        )
        return None, ActionError(
            "CONFIRMATION_EXPIRED", "The quote expired. Please request a new one."
        )
    payload = p["canonical_payload"]
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    if canonical(payload)[1] != p["payload_hash"]:
        return None, ActionError("INTERNAL_ERROR", "Quote integrity check failed.")

    # Re-check every rule at execution time, with the item row locked.
    item = await retail.get_owned_item(conn, customer_id, payload["order_item_id"], for_update=True)
    if item is None:
        return None, ActionError("NOT_FOUND", "No matching item on this account.")
    _, tier = await resolve_tier(conn, customer_id, now, contract_fault=contract_fault)
    if tier.effective_tier is None:
        return None, ActionError(
            "CONTRACT_LOOKUP_UNAVAILABLE",
            "Membership agreement could not be verified.",
            retryable=True,
        )
    e = check_return_eligibility(item.facts, tier, now=now, rules=rules, condition_attested=True)
    if not e.eligible:
        await conn.execute(
            "update pending_actions set status = 'superseded', updated_at = $2 where id = $1",
            p["id"],
            now,
        )
        code = "ACTION_CONFLICT" if "ACTION_CONFLICT" in e.reason_codes else "ITEM_NOT_ELIGIBLE"
        return None, ActionError(
            code, "The item is no longer eligible.", data={"reason_codes": e.reason_codes}
        )
    fresh = _quote_payload(customer_id, item, e)
    keys = (
        "expected_refund_cents",
        "return_fee_cents",
        "effective_tier",
        "policy_version",
        "tax_cents",
    )
    if any(fresh[k] != payload[k] for k in keys):
        await conn.execute(
            "update pending_actions set status = 'superseded', updated_at = $2 where id = $1",
            p["id"],
            now,
        )
        new = await _insert_pending(conn, session_id, customer_id, fresh, now, rules)
        return None, ActionError(
            "QUOTE_CHANGED",
            "The quote changed. Please confirm the new one.",
            data={"pending_action": new},
        )

    try:
        async with conn.transaction():  # savepoint: a unique violation must not poison the txn
            rid = await conn.fetchval(
                "insert into return_requests (order_item_id, customer_id, quantity, status,"
                " expected_refund_cents, fee_cents, policy_version, idempotency_key,"
                " pending_action_id, condition_attested, created_at)"
                " values ($1, $2, $3, 'awaiting_item', $4, $5, $6, $7, $8, true, $9) returning id",
                item.item_id,
                customer_id,
                payload["quantity"],
                payload["expected_refund_cents"],
                payload["return_fee_cents"],
                payload["policy_version"],
                p["idempotency_key"],
                p["id"],
                now,
            )
    except asyncpg.UniqueViolationError:
        return None, ActionError("ACTION_CONFLICT", "A return for this item is already open.")
    await conn.execute(
        "insert into refunds (return_id, amount_cents, created_at) values ($1, $2, $3)",
        rid,
        payload["expected_refund_cents"],
        now,
    )
    receipt = {
        "return_id": rid,
        "order_number": payload["order_number"],
        "item_id": item.item_id,
        "product": payload["product"],
        "expected_refund_cents": payload["expected_refund_cents"],
        "return_fee_cents": payload["return_fee_cents"],
        "includes_tax": payload["includes_tax"],
        "refund_business_days": payload["refund_business_days"],
        "return_status": "awaiting_item",
        "refund_status": "pending_inspection",
        "pending_action_id": p["id"],
        "created_at": now.isoformat(),
    }
    await conn.execute(
        "update pending_actions set status = 'committed', result = $2::jsonb, updated_at = $3"
        " where id = $1",
        p["id"],
        json.dumps(receipt),
        now,
    )
    return {**receipt, "duplicate": False}, None


async def create_ticket(
    conn: asyncpg.Connection,
    *,
    session_id: uuid.UUID,
    customer_id: str | None,
    order_id: str | None,
    reason: str,
    summary: str,
    priority: str,
    idempotency_key: str,
) -> dict[str, Any]:
    row = await conn.fetchrow(
        "insert into support_tickets (session_id, customer_id, order_id, reason, safe_summary,"
        " priority, idempotency_key) values ($1, $2, $3, $4, $5, $6, $7)"
        " on conflict (idempotency_key) do nothing returning id, status, priority, created_at",
        session_id,
        customer_id,
        order_id,
        reason,
        summary[:500],
        priority,
        idempotency_key,
    )
    duplicate = row is None
    if duplicate:
        row = await conn.fetchrow(
            "select id, status, priority, created_at from support_tickets"
            " where idempotency_key = $1",
            idempotency_key,
        )
    return {
        "ticket_id": row["id"],
        "status": row["status"],
        "priority": row["priority"],
        "created_at": row["created_at"].isoformat(),
        "duplicate": duplicate,
        "note": "Simulated ticket for a specialist; not a live transfer.",
    }
