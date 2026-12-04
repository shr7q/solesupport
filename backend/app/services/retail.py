"""Parameterized read queries over the synthetic retail data, always scoped to one customer."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg

from app.services.business_rules import MembershipFacts, ReturnItemFacts
from app.services.policy_config import Tier


class ContractLookupError(RuntimeError):
    """The agreement lookup failed (simulated fault or DB error): status is unknown."""


@dataclass(frozen=True)
class MembershipRecord:
    membership_id: str
    tier: Tier
    subscription_status: str
    contract_id: str | None
    contract_status: str | None
    contract_starts_at: datetime | None
    contract_ends_at: datetime | None
    terms_version: str | None

    def facts(self) -> MembershipFacts:
        return MembershipFacts(
            subscription_tier=self.tier,
            subscription_status=self.subscription_status,
            contract_status=self.contract_status,
            contract_starts_at=self.contract_starts_at,
            contract_ends_at=self.contract_ends_at,
        )


async def get_membership(
    conn: asyncpg.Connection, customer_id: str, *, contract_fault: bool = False
) -> MembershipRecord | None:
    m = await conn.fetchrow(
        "select id, tier, subscription_status from memberships where customer_id = $1",
        customer_id,
    )
    if m is None:
        return None
    if contract_fault:
        raise ContractLookupError("simulated agreement lookup failure")
    # Explicit latest selection: the most recently started agreement for the membership.
    k = await conn.fetchrow(
        "select id, status, starts_at, ends_at, terms_version from contracts"
        " where membership_id = $1 order by starts_at desc, id desc limit 1",
        m["id"],
    )
    return MembershipRecord(
        membership_id=m["id"],
        tier=Tier(m["tier"]),
        subscription_status=m["subscription_status"],
        contract_id=k["id"] if k else None,
        contract_status=k["status"] if k else None,
        contract_starts_at=k["starts_at"] if k else None,
        contract_ends_at=k["ends_at"] if k else None,
        terms_version=k["terms_version"] if k else None,
    )


_ITEMS_SQL = """
select i.id as item_id, i.sku, inv.size, p.name as product_name, p.color, i.quantity,
       i.paid_unit_cents, i.unit_tax_cents, i.final_sale, i.customized, i.returned_qty,
       exists(select 1 from return_requests r where r.order_item_id = i.id
              and r.status in ('awaiting_item', 'pending_inspection')) as open_return,
       exists(select 1 from exchanges x where x.order_item_id = i.id
              and x.status in ('reserved', 'awaiting_item')) as open_exchange
from order_items i join inventory inv on inv.sku = i.sku join products p on p.id = inv.product_id
where i.order_id = $1 order by i.id
"""


def _item_view(r: asyncpg.Record) -> dict[str, Any]:
    return {
        "item_id": r["item_id"],
        "product": r["product_name"],
        "color": r["color"],
        "size": float(r["size"]),
        "sku": r["sku"],
        "quantity": r["quantity"],
        "paid_unit_cents": r["paid_unit_cents"],
        "unit_tax_cents": r["unit_tax_cents"],
        "final_sale": r["final_sale"],
        "customized": r["customized"],
        "returned_qty": r["returned_qty"],
        "open_return_or_exchange": r["open_return"] or r["open_exchange"],
    }


async def list_orders(
    conn: asyncpg.Connection, customer_id: str, *, limit: int, status: str | None
) -> list[dict[str, Any]]:
    rows = await conn.fetch(
        "select id, order_number, ordered_at, delivered_at, status from orders"
        " where customer_id = $1 and ($2::text is null or status = $2)"
        " order by ordered_at desc, id desc limit $3",
        customer_id,
        status,
        limit,
    )
    out = []
    for o in rows:
        items = await conn.fetch(_ITEMS_SQL, o["id"])
        out.append(
            {
                "order_number": o["order_number"],
                "ordered_at": o["ordered_at"].isoformat(),
                "delivered_at": o["delivered_at"].isoformat() if o["delivered_at"] else None,
                "status": o["status"],
                "items": [
                    {k: v for k, v in _item_view(i).items() if k in ("item_id", "product", "size")}
                    for i in items
                ],
            }
        )
    return out


async def get_owned_order(
    conn: asyncpg.Connection, customer_id: str, order_number: str
) -> dict[str, Any] | None:
    """The order only if it belongs to the customer. Unknown and foreign orders look the same."""
    o = await conn.fetchrow(
        "select id, order_number, ordered_at, delivered_at, status, currency,"
        " outbound_shipping_cents from orders where order_number = $1 and customer_id = $2",
        order_number.strip().upper(),
        customer_id,
    )
    if o is None:
        return None
    items = await conn.fetch(_ITEMS_SQL, o["id"])
    return {
        "order_id": o["id"],
        "order_number": o["order_number"],
        "ordered_at": o["ordered_at"].isoformat(),
        "delivered_at": o["delivered_at"].isoformat() if o["delivered_at"] else None,
        "status": o["status"],
        "currency": o["currency"],
        "outbound_shipping_cents": o["outbound_shipping_cents"],
        "items": [_item_view(i) for i in items],
    }


async def get_shipment(conn: asyncpg.Connection, order_id: str) -> dict[str, Any] | None:
    s = await conn.fetchrow(
        "select carrier_name, tracking_code, status, eta_start, eta_end, updated_at, events"
        " from shipments where order_id = $1",
        order_id,
    )
    if s is None:
        return None
    events = s["events"] if isinstance(s["events"], list) else json.loads(s["events"])
    return {
        "carrier": s["carrier_name"],
        "tracking_code": s["tracking_code"],
        "status": s["status"],
        "eta_available": s["eta_start"] is not None,
        "eta_start": s["eta_start"].isoformat() if s["eta_start"] else None,
        "eta_end": s["eta_end"].isoformat() if s["eta_end"] else None,
        "last_update": s["updated_at"].isoformat(),
        "events": events,
    }


@dataclass(frozen=True)
class OwnedItem:
    item_id: str
    order_id: str
    order_number: str
    product: str
    size: float
    facts: ReturnItemFacts


async def get_owned_item(
    conn: asyncpg.Connection, customer_id: str, item_id: str, *, for_update: bool = False
) -> OwnedItem | None:
    lock = " for update of i" if for_update else ""
    r = await conn.fetchrow(
        f"""
        select i.id, i.order_id, o.order_number, o.status as order_status, o.delivered_at,
               i.quantity, i.returned_qty, i.paid_unit_cents, i.unit_tax_cents, i.final_sale,
               i.customized, p.name as product, inv.size
        from order_items i join orders o on o.id = i.order_id
        join inventory inv on inv.sku = i.sku join products p on p.id = inv.product_id
        where i.id = $1 and o.customer_id = $2{lock}
        """,
        item_id.strip().upper(),
        customer_id,
    )
    if r is None:
        return None
    open_request = await conn.fetchval(
        "select exists(select 1 from return_requests where order_item_id = $1"
        " and status in ('awaiting_item', 'pending_inspection'))"
        " or exists(select 1 from exchanges where order_item_id = $1"
        " and status in ('reserved', 'awaiting_item'))",
        r["id"],
    )
    return OwnedItem(
        item_id=r["id"],
        order_id=r["order_id"],
        order_number=r["order_number"],
        product=r["product"],
        size=float(r["size"]),
        facts=ReturnItemFacts(
            order_status=r["order_status"],
            delivered_at=r["delivered_at"],
            quantity=r["quantity"],
            returned_qty=r["returned_qty"],
            paid_unit_cents=r["paid_unit_cents"],
            unit_tax_cents=r["unit_tax_cents"],
            final_sale=r["final_sale"],
            customized=r["customized"],
            has_open_request=bool(open_request),
        ),
    )
