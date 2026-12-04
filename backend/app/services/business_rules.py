"""Deterministic membership and return rules (spec sections 5.1, 5.2).

Pure functions over typed facts: no IO, no clock reads (callers pass `now`), integer cents.
The LLM never decides eligibility or amounts; these functions do.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Literal

from app.services.policy_config import PolicyRules, Tier


class ContractState(StrEnum):
    active = "active"  # paid tier, agreement valid right now
    inactive = "inactive"  # expired / suspended / cancelled / outside validity window / missing
    unknown = "unknown"  # lookup failed: NOT the same as inactive
    not_required = "not_required"  # standard tier needs no agreement


@dataclass(frozen=True)
class MembershipFacts:
    """What the membership + contract lookups returned. `lookup_failed` marks a failed contract
    lookup so it is never mistaken for an expired agreement."""

    subscription_tier: Tier
    subscription_status: str  # active | past_due | cancelled
    contract_status: str | None = None  # active | expired | suspended | cancelled | None
    contract_starts_at: datetime | None = None
    contract_ends_at: datetime | None = None
    lookup_failed: bool = False


@dataclass(frozen=True)
class TierResolution:
    subscription_tier: Tier
    effective_tier: Tier | None  # None only when the contract state is unknown
    contract_state: ContractState
    reason_code: str | None  # why premium was not applied, if it was not


def resolve_effective_tier(facts: MembershipFacts, now: datetime) -> TierResolution:
    """Effective tier = paid tier only with an active subscription and an agreement that is
    active and valid at `now` (start inclusive, end exclusive, UTC). Otherwise Standard. A failed
    lookup yields effective_tier=None so personalized actions are blocked, not downgraded."""
    _require_aware(now)
    tier = facts.subscription_tier
    if tier == Tier.standard:
        return TierResolution(tier, Tier.standard, ContractState.not_required, None)
    if facts.lookup_failed:
        return TierResolution(tier, None, ContractState.unknown, "CONTRACT_LOOKUP_UNAVAILABLE")
    if facts.subscription_status != "active":
        return TierResolution(tier, Tier.standard, ContractState.inactive, "SUBSCRIPTION_INACTIVE")
    if facts.contract_status != "active" or facts.contract_starts_at is None:
        return TierResolution(tier, Tier.standard, ContractState.inactive, "CONTRACT_INACTIVE")
    starts = facts.contract_starts_at
    ends = facts.contract_ends_at
    _require_aware(starts)
    if ends is not None:
        _require_aware(ends)
    if not (starts <= now and (ends is None or now < ends)):
        return TierResolution(tier, Tier.standard, ContractState.inactive, "CONTRACT_INACTIVE")
    return TierResolution(tier, tier, ContractState.active, None)


@dataclass(frozen=True)
class ReturnItemFacts:
    order_status: str
    delivered_at: datetime | None
    quantity: int
    returned_qty: int
    paid_unit_cents: int
    unit_tax_cents: int
    final_sale: bool
    customized: bool
    has_open_request: bool  # open return or exchange already exists for this item


@dataclass(frozen=True)
class RefundQuote:
    quantity: int
    item_subtotal_cents: int  # paid amount after discount, excluding tax
    tax_cents: int
    return_fee_cents: int
    expected_refund_cents: int
    includes_tax: bool
    refund_business_days: tuple[int, int]
    outbound_shipping_refunded: bool


Decision = Literal["eligible", "ineligible", "needs_attestation", "unavailable"]


@dataclass(frozen=True)
class ReturnEligibility:
    decision: Decision
    reason_codes: list[str]
    effective_tier: Tier | None
    policy_version: str
    window_days: int | None = None
    elapsed_days: int | None = None
    deadline: date | None = None  # last eligible calendar day, store timezone
    days_remaining: int | None = None
    quote: RefundQuote | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def eligible(self) -> bool:
        return self.decision == "eligible"


def elapsed_calendar_days(delivered_at: datetime, now: datetime, rules: PolicyRules) -> int:
    """Calendar days from delivery to now in the store timezone (delivery day = 0)."""
    _require_aware(delivered_at)
    _require_aware(now)
    tz = rules.tz
    return (now.astimezone(tz).date() - delivered_at.astimezone(tz).date()).days


def compute_refund_quote(
    item: ReturnItemFacts, quantity: int, tier: Tier, rules: PolicyRules
) -> RefundQuote:
    """Expected refund = (paid unit + unit tax) * qty - return fee, capped by what is still
    refundable on the line and floored at zero. Outbound shipping is never refunded here."""
    tr = rules.tier(tier)
    subtotal = item.paid_unit_cents * quantity
    tax = item.unit_tax_cents * quantity
    remaining_units = max(item.quantity - item.returned_qty, 0)
    refundable_cap = (item.paid_unit_cents + item.unit_tax_cents) * remaining_units
    gross = min(subtotal + tax, refundable_cap)
    expected = max(gross - tr.return_fee_cents, 0)
    return RefundQuote(
        quantity=quantity,
        item_subtotal_cents=subtotal,
        tax_cents=tax,
        return_fee_cents=tr.return_fee_cents,
        expected_refund_cents=expected,
        includes_tax=tax > 0,
        refund_business_days=tr.refund_business_days,
        outbound_shipping_refunded=rules.returns.outbound_shipping_refundable,
    )


def check_return_eligibility(
    item: ReturnItemFacts,
    tier: TierResolution,
    *,
    now: datetime,
    rules: PolicyRules,
    condition_attested: bool | None,
    quantity: int = 1,
) -> ReturnEligibility:
    """Ordinary-return eligibility. Hard failures are collected so the reply can explain all of
    them; a missing condition attestation only matters when nothing else fails."""
    version = rules.policy_version
    if tier.effective_tier is None:
        return ReturnEligibility(
            "unavailable", [tier.reason_code or "CONTRACT_LOOKUP_UNAVAILABLE"], None, version
        )
    eff = tier.effective_tier
    tr = rules.tier(eff)
    reasons: list[str] = []
    notes: list[str] = []
    if tier.reason_code:
        notes.append(f"standard_rules_applied:{tier.reason_code}")

    remaining = item.quantity - item.returned_qty
    if quantity < 1 or quantity > rules.returns.max_quantity_per_action or quantity > remaining:
        reasons.append("QUANTITY_INVALID" if remaining > 0 else "ALREADY_RETURNED")
    if item.final_sale and not rules.returns.final_sale_allowed:
        reasons.append("FINAL_SALE")
    if item.customized and not rules.returns.customized_allowed:
        reasons.append("CUSTOMIZED")
    if item.has_open_request:
        reasons.append("ACTION_CONFLICT")

    elapsed = deadline = days_remaining = None
    if rules.returns.require_delivered and (
        item.order_status != "delivered" or item.delivered_at is None
    ):
        reasons.append("NOT_DELIVERED")
    elif item.delivered_at is not None:
        elapsed = elapsed_calendar_days(item.delivered_at, now, rules)
        if elapsed < 0:
            reasons.append("INVALID_DELIVERY_DATE")
            elapsed = None
        else:
            delivered_local = item.delivered_at.astimezone(rules.tz).date()
            last_day = tr.return_days if rules.returns.window_inclusive else tr.return_days - 1
            deadline = delivered_local + timedelta(days=last_day)
            days_remaining = last_day - elapsed
            if elapsed > last_day:
                reasons.append("RETURN_WINDOW_EXCEEDED")

    common = dict(
        effective_tier=eff,
        policy_version=version,
        window_days=tr.return_days,
        elapsed_days=elapsed,
        deadline=deadline,
        days_remaining=days_remaining if days_remaining is None else max(days_remaining, 0),
        notes=notes,
    )
    if reasons:
        return ReturnEligibility("ineligible", reasons, **common)
    quote = compute_refund_quote(item, quantity, eff, rules)
    if rules.returns.require_condition_attestation and condition_attested is not True:
        code = "CONDITION_UNCONFIRMED" if condition_attested is None else "CONDITION_NOT_MET"
        decision: Decision = "needs_attestation" if condition_attested is None else "ineligible"
        return ReturnEligibility(decision, [code], quote=quote, **common)
    return ReturnEligibility("eligible", [], quote=quote, **common)


@dataclass(frozen=True)
class DefectCoverage:
    covered: bool
    coverage_days: int
    elapsed_days: int | None
    action: Literal["escalate", "not_covered", "unavailable"]


def defect_coverage(
    delivered_at: datetime | None, tier: TierResolution, *, now: datetime, rules: PolicyRules
) -> DefectCoverage:
    """Manufacturing defects are escalated to a human in the MVP, never auto-denied under
    ordinary return rules. Coverage window depends on effective tier."""
    if tier.effective_tier is None:
        return DefectCoverage(False, 0, None, "unavailable")
    days = rules.tier(tier.effective_tier).warranty_days
    if delivered_at is None:
        return DefectCoverage(False, days, None, "escalate")
    elapsed = elapsed_calendar_days(delivered_at, now, rules)
    covered = 0 <= elapsed <= days
    return DefectCoverage(covered, days, elapsed, "escalate" if covered else "not_covered")


def _require_aware(dt: datetime) -> None:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")
