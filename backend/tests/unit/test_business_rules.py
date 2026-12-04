from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.config import REPO_ROOT
from app.seed.fixtures import DemoClock, expected_cases, load_fixture_file
from app.services.business_rules import (
    ContractState,
    MembershipFacts,
    ReturnItemFacts,
    check_return_eligibility,
    compute_refund_quote,
    defect_coverage,
    resolve_effective_tier,
)
from app.services.policy_config import Tier, load_policy_rules

RULES = load_policy_rules()
NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=NY)


def at_days_ago(days: int, hour: int = 14) -> datetime:
    return datetime(2026, 12, 2, hour, tzinfo=NY) - timedelta(days=days)


def gold(status="active", starts=-100, ends=None, sub="active", failed=False):
    return MembershipFacts(
        subscription_tier=Tier.gold,
        subscription_status=sub,
        contract_status=status,
        contract_starts_at=NOW + timedelta(days=starts),
        contract_ends_at=None if ends is None else NOW + timedelta(days=ends),
        lookup_failed=failed,
    )


def item(days_ago=10, **kw) -> ReturnItemFacts:
    base = dict(
        order_status="delivered",
        delivered_at=at_days_ago(days_ago),
        quantity=1,
        returned_qty=0,
        paid_unit_cents=12900,
        unit_tax_cents=0,
        final_sale=False,
        customized=False,
        has_open_request=False,
    )
    base.update(kw)
    return ReturnItemFacts(**base)


def eligibility(facts: ReturnItemFacts, m: MembershipFacts, attested=True):
    return check_return_eligibility(
        facts, resolve_effective_tier(m, NOW), now=NOW, rules=RULES, condition_attested=attested
    )


STANDARD = MembershipFacts(subscription_tier=Tier.standard, subscription_status="active")
ELITE = MembershipFacts(
    subscription_tier=Tier.elite,
    subscription_status="active",
    contract_status="active",
    contract_starts_at=NOW - timedelta(days=10),
)


# --- effective tier -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("facts", "tier", "state", "reason"),
    [
        (gold(), Tier.gold, ContractState.active, None),
        (gold("expired"), Tier.standard, ContractState.inactive, "CONTRACT_INACTIVE"),
        (gold("suspended"), Tier.standard, ContractState.inactive, "CONTRACT_INACTIVE"),
        (gold("cancelled"), Tier.standard, ContractState.inactive, "CONTRACT_INACTIVE"),
        (gold(status=None), Tier.standard, ContractState.inactive, "CONTRACT_INACTIVE"),
        (gold(sub="past_due"), Tier.standard, ContractState.inactive, "SUBSCRIPTION_INACTIVE"),
        (gold(failed=True), None, ContractState.unknown, "CONTRACT_LOOKUP_UNAVAILABLE"),
        (STANDARD, Tier.standard, ContractState.not_required, None),
    ],
)
def test_effective_tier(facts, tier, state, reason):
    r = resolve_effective_tier(facts, NOW)
    assert (r.effective_tier, r.contract_state, r.reason_code) == (tier, state, reason)


def test_contract_validity_window_start_inclusive_end_exclusive():
    starts_now = gold(starts=0)
    assert resolve_effective_tier(starts_now, NOW).effective_tier == Tier.gold
    ends_now = gold(ends=0)
    assert resolve_effective_tier(ends_now, NOW).effective_tier == Tier.standard
    future = gold(starts=1)
    assert resolve_effective_tier(future, NOW).effective_tier == Tier.standard
    # "active" status but past its end date is not active.
    assert resolve_effective_tier(gold(ends=-1), NOW).contract_state == ContractState.inactive


def test_naive_datetimes_rejected():
    with pytest.raises(ValueError):
        resolve_effective_tier(gold(), datetime(2026, 12, 2))


# --- window boundaries ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("membership", "days", "eligible", "remaining"),
    [
        (STANDARD, 30, True, 0),
        (STANDARD, 31, False, 0),
        (gold(), 60, True, 0),
        (gold(), 61, False, 0),
        (ELITE, 90, True, 0),
        (ELITE, 91, False, 0),
        (gold(), 0, True, 60),
    ],
)
def test_inclusive_window_boundaries(membership, days, eligible, remaining):
    r = eligibility(item(days), membership)
    assert r.eligible is eligible
    assert r.days_remaining == remaining
    if not eligible:
        assert r.reason_codes == ["RETURN_WINDOW_EXCEEDED"]


def test_calendar_days_use_store_timezone_not_utc():
    # Delivered 11:30pm New York (04:30 UTC next day). Now is 45 NY calendar days later.
    delivered = datetime(2026, 10, 18, 23, 30, tzinfo=NY)
    now = datetime(2026, 12, 2, 0, 30, tzinfo=NY)
    r = check_return_eligibility(
        item(delivered_at=delivered),
        resolve_effective_tier(gold(), now),
        now=now,
        rules=RULES,
        condition_attested=True,
    )
    assert r.elapsed_days == 45
    assert r.deadline == date(2026, 12, 17)
    assert r.days_remaining == 15


def test_deadline_is_last_eligible_day():
    r = eligibility(item(45), gold())
    assert r.deadline == date(2026, 12, 17)  # delivered Oct 18 + 60
    assert r.elapsed_days == 45 and r.days_remaining == 15


# --- exclusions, status and dates -----------------------------------------------------------


@pytest.mark.parametrize(
    ("kw", "code"),
    [
        ({"final_sale": True}, "FINAL_SALE"),
        ({"customized": True}, "CUSTOMIZED"),
        ({"has_open_request": True}, "ACTION_CONFLICT"),
        ({"returned_qty": 1}, "ALREADY_RETURNED"),
        ({"order_status": "in_transit", "delivered_at": None}, "NOT_DELIVERED"),
        ({"order_status": "delivered", "delivered_at": None}, "NOT_DELIVERED"),
        ({"delivered_at": at_days_ago(-3)}, "INVALID_DELIVERY_DATE"),
    ],
)
def test_ineligible_reasons(kw, code):
    r = eligibility(item(**kw), gold())
    assert r.decision == "ineligible"
    assert code in r.reason_codes
    assert r.quote is None


def test_multiple_reasons_are_all_reported():
    r = eligibility(item(70, final_sale=True), gold())
    assert set(r.reason_codes) == {"FINAL_SALE", "RETURN_WINDOW_EXCEEDED"}


def test_quantity_limit_one_unit_per_action():
    r = check_return_eligibility(
        item(quantity=2),
        resolve_effective_tier(gold(), NOW),
        now=NOW,
        rules=RULES,
        condition_attested=True,
        quantity=2,
    )
    assert r.reason_codes == ["QUANTITY_INVALID"]


def test_condition_attestation_missing_vs_denied():
    missing = eligibility(item(), gold(), attested=None)
    assert missing.decision == "needs_attestation"
    assert missing.reason_codes == ["CONDITION_UNCONFIRMED"]
    denied = eligibility(item(), gold(), attested=False)
    assert denied.decision == "ineligible"
    assert denied.reason_codes == ["CONDITION_NOT_MET"]


def test_unknown_contract_blocks_instead_of_downgrading():
    r = eligibility(item(), gold(failed=True))
    assert r.decision == "unavailable"
    assert r.reason_codes == ["CONTRACT_LOOKUP_UNAVAILABLE"]
    assert r.quote is None and r.effective_tier is None


def test_inactive_contract_uses_standard_rules_and_notes_it():
    r = eligibility(item(20, paid_unit_cents=11000), gold("suspended"))
    assert r.eligible and r.effective_tier == Tier.standard
    assert r.quote.expected_refund_cents == 11000 - 799
    assert any("CONTRACT_INACTIVE" in n for n in r.notes)


# --- refund math ----------------------------------------------------------------------------


def test_refund_includes_tax_and_subtracts_standard_fee():
    q = compute_refund_quote(
        item(paid_unit_cents=8999, unit_tax_cents=720), 1, Tier.standard, RULES
    )
    assert q.expected_refund_cents == 8999 + 720 - 799
    assert q.includes_tax and q.return_fee_cents == 799
    assert q.outbound_shipping_refunded is False
    assert q.refund_business_days == (7, 10)


def test_refund_never_negative():
    q = compute_refund_quote(item(paid_unit_cents=500), 1, Tier.standard, RULES)
    assert q.expected_refund_cents == 0


def test_refund_capped_by_remaining_refundable_units():
    facts = item(quantity=2, returned_qty=1, paid_unit_cents=1000, unit_tax_cents=100)
    assert compute_refund_quote(facts, 2, Tier.gold, RULES).expected_refund_cents == 1100


def test_premium_tiers_have_no_return_fee():
    for t in (Tier.gold, Tier.elite):
        assert compute_refund_quote(item(), 1, t, RULES).expected_refund_cents == 12900


# --- defect coverage ------------------------------------------------------------------------


def test_defect_claims_escalate_within_tier_coverage():
    std = resolve_effective_tier(STANDARD, NOW)
    assert defect_coverage(at_days_ago(90), std, now=NOW, rules=RULES).action == "escalate"
    assert defect_coverage(at_days_ago(91), std, now=NOW, rules=RULES).action == "not_covered"
    elite = resolve_effective_tier(ELITE, NOW)
    assert defect_coverage(at_days_ago(200), elite, now=NOW, rules=RULES).covered


# --- curated fixtures agree with the rules --------------------------------------------------


FIXTURES = load_fixture_file(REPO_ROOT / "data" / "seed" / "fixtures.json")


@pytest.mark.parametrize("base", [date(2026, 12, 2), date(2027, 3, 14), date(2026, 7, 1)])
def test_fixture_expectations_hold_for_any_base_date(base):
    """Hand-written outcomes in fixtures.json match the rules (DST and month ends included)."""
    clock = DemoClock(base, RULES.tz)
    now = datetime.combine(base, datetime.min.time().replace(hour=12), RULES.tz).astimezone(UTC)
    cases = list(expected_cases(FIXTURES, clock))
    assert len(cases) >= 20
    for case in cases:
        tier = resolve_effective_tier(case.membership, now)
        r = check_return_eligibility(
            case.return_item, tier, now=now, rules=RULES, condition_attested=True
        )
        e = case.item.expected
        label = f"{case.order.order_number} ({case.customer.demo_key})"
        assert r.decision == e.decision, label
        assert r.effective_tier == e.effective_tier, label
        assert sorted(r.reason_codes) == sorted(e.reason_codes), label
        if e.expected_refund_cents is not None:
            assert r.quote.expected_refund_cents == e.expected_refund_cents, label
        if e.days_remaining is not None:
            assert r.days_remaining == e.days_remaining, label
        if e.defect:
            d = defect_coverage(case.return_item.delivered_at, tier, now=now, rules=RULES)
            assert d.action == e.defect, label


def test_alex_fixture_matches_spec_example():
    alex = next(c for c in FIXTURES.customers if c.demo_key == "alex-gold")
    numbers = [o.order_number for o in alex.orders]
    assert numbers == ["SS-10482", "SS-10483", "SS-10484"]
    e = alex.orders[0].items[0].expected
    assert (e.expected_refund_cents, e.days_remaining) == (12900, 15)
