"""Typed demo fixtures (data/seed/fixtures.json) and a transactional loader.

Fixture dates are signed day offsets from a base date in the store timezone, so the demo stays
current: "delivered 45 days ago" is always 45 days before DEMO_BASE_DATE (default: today).
Loading replaces all retail rows in one transaction; that is also the admin demo reset.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import asyncpg
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.business_rules import MembershipFacts, ReturnItemFacts
from app.services.demo_identity import demo_code, hash_code
from app.services.policy_config import PolicyRules, Tier

OrderStatus = Literal[
    "processing", "shipped", "in_transit", "out_for_delivery", "delivered", "delayed", "lost",
    "cancelled",
]  # fmt: skip


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ProductFx(_M):
    id: str
    sku_prefix: str
    name: str
    color: str
    base_price_cents: int = Field(ge=0)
    description: str
    sizes: dict[str, int]  # size -> available qty

    def skus(self) -> dict[str, tuple[Decimal, int]]:
        return {f"{self.sku_prefix}-{s}": (Decimal(s), q) for s, q in self.sizes.items()}


class ExpectedFx(_M):
    decision: Literal["eligible", "ineligible", "needs_attestation", "unavailable"]
    effective_tier: Tier
    expected_refund_cents: int | None = None
    days_remaining: int | None = None
    reason_codes: list[str] = Field(default_factory=list)
    defect: Literal["escalate", "not_covered"] | None = None


class ItemFx(_M):
    id: str
    sku: str
    quantity: int = Field(gt=0)
    paid_unit_cents: int = Field(ge=0)
    unit_tax_cents: int = Field(ge=0)
    final_sale: bool = False
    customized: bool = False
    returned_qty: int = Field(default=0, ge=0)
    expected: ExpectedFx | None = None


class EventFx(_M):
    day: int
    status: OrderStatus
    description: str


class ShipmentFx(_M):
    status: OrderStatus
    eta_start: int | None
    eta_end: int | None
    events: list[EventFx]


class OrderFx(_M):
    id: str
    order_number: str = Field(pattern=r"^SS-\d{5}$")
    ordered: int
    delivered: int | None
    status: OrderStatus
    outbound_shipping_cents: int = Field(ge=0)
    shipment: ShipmentFx | None = None
    items: list[ItemFx] = Field(min_length=1)

    @model_validator(mode="after")
    def _dates(self) -> OrderFx:
        if (self.status == "delivered") != (self.delivered is not None):
            raise ValueError(f"{self.id}: delivered date must be set iff status is delivered")
        if self.delivered is not None and self.delivered < self.ordered:
            raise ValueError(f"{self.id}: delivered before ordered")
        return self


class MembershipFx(_M):
    id: str
    tier: Tier
    subscription_status: Literal["active", "past_due", "cancelled"]
    starts: int


class ContractFx(_M):
    id: str
    status: Literal["active", "expired", "suspended", "cancelled"]
    starts: int
    ends: int | None
    terms_version: str


class PriorReturnFx(_M):
    id: str
    order_item_id: str
    status: Literal["awaiting_item", "pending_inspection", "completed", "cancelled"]
    expected_refund_cents: int = Field(ge=0)
    fee_cents: int = Field(ge=0)
    created: int


class CustomerFx(_M):
    id: str
    demo_key: str = Field(pattern=r"^[a-z0-9-]+$")
    display_name: str
    scenario: str
    membership: MembershipFx
    contract: ContractFx | None
    orders: list[OrderFx]
    prior_returns: list[PriorReturnFx] = Field(default_factory=list)

    @property
    def email(self) -> str:
        return f"{self.demo_key}@example.invalid"


class Fixtures(_M):
    fixture_version: str
    notes: str
    carrier_name: str
    products: list[ProductFx]
    customers: list[CustomerFx]

    @model_validator(mode="after")
    def _integrity(self) -> Fixtures:
        def unique(name: str, values: list[str]) -> None:
            dupes = {v for v in values if values.count(v) > 1}
            if dupes:
                raise ValueError(f"duplicate {name}: {sorted(dupes)}")

        skus = [s for p in self.products for s in p.skus()]
        unique("product id", [p.id for p in self.products])
        unique("sku", skus)
        unique("customer id", [c.id for c in self.customers])
        unique("demo key", [c.demo_key for c in self.customers])
        orders = [o for c in self.customers for o in c.orders]
        unique("order id", [o.id for o in orders])
        unique("order number", [o.order_number for o in orders])
        items = [i for o in orders for i in o.items]
        unique("item id", [i.id for i in items])
        sku_set = set(skus)
        for i in items:
            if i.sku not in sku_set:
                raise ValueError(f"{i.id}: unknown sku {i.sku}")
            if i.returned_qty > i.quantity:
                raise ValueError(f"{i.id}: returned_qty exceeds quantity")
        for c in self.customers:
            own = {i.id: i for o in c.orders for i in o.items}
            if c.membership.tier == Tier.standard and c.contract is not None:
                raise ValueError(f"{c.id}: standard tier must not have a paid agreement")
            for r in c.prior_returns:
                if r.order_item_id not in own:
                    raise ValueError(f"{c.id}: prior return for item it does not own")
            for item_id, item in own.items():
                done = sum(
                    1 for r in c.prior_returns
                    if r.order_item_id == item_id and r.status == "completed"
                )  # fmt: skip
                if done != item.returned_qty:
                    raise ValueError(f"{item_id}: returned_qty does not match completed returns")
        return self


def load_fixture_file(path: Path) -> Fixtures:
    return Fixtures.model_validate(json.loads(path.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class DemoClock:
    """Resolves day offsets against a base date in the store timezone."""

    base_date: date
    tz: ZoneInfo

    def at(self, offset_days: int, hour: int = 14) -> datetime:
        local = datetime.combine(self.base_date + timedelta(days=offset_days), time(hour), self.tz)
        return local.astimezone(UTC)

    def midnight(self, offset_days: int) -> datetime:
        return self.at(offset_days, hour=0)

    def day(self, offset_days: int) -> date:
        return self.base_date + timedelta(days=offset_days)

    @classmethod
    def for_rules(cls, rules: PolicyRules, base_date: date | None = None) -> DemoClock:
        tz = rules.tz
        return cls(base_date or datetime.now(tz).date(), tz)


def _default_shipment(o: OrderFx) -> ShipmentFx:
    events = [
        EventFx(day=o.ordered + 1, status="shipped", description="Package left the warehouse")
    ]
    if o.delivered is not None:
        events.append(EventFx(day=o.delivered, status="delivered", description="Delivered"))
        return ShipmentFx(
            status="delivered", eta_start=o.delivered, eta_end=o.delivered, events=events
        )
    return ShipmentFx(status=o.status, eta_start=None, eta_end=None, events=events)


RETAIL_TABLES = (
    "refunds", "return_requests", "exchanges", "shipments", "order_items", "orders",
    "inventory", "products", "contracts", "memberships", "customers",
)  # fmt: skip
# Session-linked rows reference customers and orders, so a demo reset clears them too: every
# open session is invalidated and must pick a profile again.
SESSION_TABLES = ("trace_events", "support_tickets", "messages", "pending_actions", "sessions")


async def load_fixtures(
    conn: asyncpg.Connection,
    fx: Fixtures,
    *,
    clock: DemoClock,
    rules: PolicyRules,
    app_secret: str,
) -> dict[str, int]:
    """Replace all retail rows with the fixtures, atomically. Returns row counts per table."""
    async with conn.transaction():
        await conn.execute(f"truncate {', '.join(SESSION_TABLES + RETAIL_TABLES)}")
        await conn.executemany(
            "insert into products (id, name, description, color, base_price_cents)"
            " values ($1, $2, $3, $4, $5)",
            [(p.id, p.name, p.description, p.color, p.base_price_cents) for p in fx.products],
        )
        await conn.executemany(
            "insert into inventory (sku, product_id, size, available_qty) values ($1, $2, $3, $4)",
            [(sku, p.id, size, qty) for p in fx.products for sku, (size, qty) in p.skus().items()],
        )
        for c in fx.customers:
            await _insert_customer(conn, c, fx.carrier_name, clock, rules, app_secret)
        counts = {}
        for t in RETAIL_TABLES:
            counts[t] = await conn.fetchval(f"select count(*) from {t}")
    return counts


async def _insert_customer(
    conn: asyncpg.Connection,
    c: CustomerFx,
    carrier: str,
    clock: DemoClock,
    rules: PolicyRules,
    app_secret: str,
) -> None:
    code = demo_code(c.demo_key, app_secret)
    await conn.execute(
        "insert into customers (id, demo_key, display_name, email, verification_secret_hash)"
        " values ($1, $2, $3, $4, $5)",
        c.id, c.demo_key, c.display_name, c.email, hash_code(c.id, code),
    )  # fmt: skip
    m = c.membership
    await conn.execute(
        "insert into memberships (id, customer_id, tier, subscription_status, starts_at)"
        " values ($1, $2, $3, $4, $5)",
        m.id, c.id, m.tier.value, m.subscription_status, clock.midnight(m.starts),
    )  # fmt: skip
    if c.contract:
        k = c.contract
        await conn.execute(
            "insert into contracts (id, membership_id, status, starts_at, ends_at, terms_version)"
            " values ($1, $2, $3, $4, $5, $6)",
            k.id, m.id, k.status, clock.midnight(k.starts),
            None if k.ends is None else clock.midnight(k.ends), k.terms_version,
        )  # fmt: skip
    for o in c.orders:
        await conn.execute(
            "insert into orders (id, order_number, customer_id, ordered_at, delivered_at, status,"
            " outbound_shipping_cents) values ($1, $2, $3, $4, $5, $6, $7)",
            o.id, o.order_number, c.id, clock.at(o.ordered, 10),
            None if o.delivered is None else clock.at(o.delivered), o.status,
            o.outbound_shipping_cents,
        )  # fmt: skip
        await conn.executemany(
            "insert into order_items (id, order_id, sku, quantity, paid_unit_cents, unit_tax_cents,"
            " final_sale, customized, returned_qty) values ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            [
                (i.id, o.id, i.sku, i.quantity, i.paid_unit_cents, i.unit_tax_cents,
                 i.final_sale, i.customized, i.returned_qty)
                for i in o.items
            ],
        )  # fmt: skip
        s = o.shipment or _default_shipment(o)
        events = [
            {"at": clock.at(e.day, 9).isoformat(), "status": e.status, "description": e.description}
            for e in s.events
        ]
        last_event_day = max((e.day for e in s.events), default=o.ordered)
        await conn.execute(
            "insert into shipments (id, order_id, carrier_name, tracking_code, status, eta_start,"
            " eta_end, updated_at, events) values ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb)",
            f"SHP-{o.id[4:]}", o.id, carrier, f"PP-TEST-{o.order_number[3:]}", s.status,
            None if s.eta_start is None else clock.day(s.eta_start),
            None if s.eta_end is None else clock.day(s.eta_end),
            clock.at(last_event_day, 9), json.dumps(events),
        )  # fmt: skip
    for r in c.prior_returns:
        await conn.execute(
            "insert into return_requests (id, order_item_id, customer_id, quantity, status,"
            " expected_refund_cents, fee_cents, policy_version, idempotency_key, created_at)"
            " values ($1, $2, $3, 1, $4, $5, $6, $7, $8, $9)",
            r.id, r.order_item_id, c.id, r.status, r.expected_refund_cents, r.fee_cents,
            rules.policy_version, f"seed:{r.id}", clock.at(r.created),
        )  # fmt: skip
        if r.status in ("awaiting_item", "pending_inspection"):
            await conn.execute(
                "insert into refunds (return_id, amount_cents) values ($1, $2)",
                r.id, r.expected_refund_cents,
            )  # fmt: skip


@dataclass(frozen=True)
class ExpectedCase:
    customer: CustomerFx
    order: OrderFx
    item: ItemFx
    membership: MembershipFacts
    return_item: ReturnItemFacts


def expected_cases(fx: Fixtures, clock: DemoClock) -> Iterator[ExpectedCase]:
    """Fixture items with hand-written expectations, as typed facts for the business rules."""
    for c in fx.customers:
        k = c.contract
        membership = MembershipFacts(
            subscription_tier=c.membership.tier,
            subscription_status=c.membership.subscription_status,
            contract_status=k.status if k else None,
            contract_starts_at=clock.midnight(k.starts) if k else None,
            contract_ends_at=clock.midnight(k.ends) if k and k.ends is not None else None,
        )
        open_items = {
            r.order_item_id
            for r in c.prior_returns
            if r.status in ("awaiting_item", "pending_inspection")
        }
        for o in c.orders:
            for i in o.items:
                if i.expected is None:
                    continue
                yield ExpectedCase(
                    c, o, i, membership,
                    ReturnItemFacts(
                        order_status=o.status,
                        delivered_at=None if o.delivered is None else clock.at(o.delivered),
                        quantity=i.quantity,
                        returned_qty=i.returned_qty,
                        paid_unit_cents=i.paid_unit_cents,
                        unit_tax_cents=i.unit_tax_cents,
                        final_sale=i.final_sale,
                        customized=i.customized,
                        has_open_request=i.id in open_items,
                    ),
                )  # fmt: skip
