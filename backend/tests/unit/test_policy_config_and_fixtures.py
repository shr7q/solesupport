import copy
import json

import pytest
import yaml
from pydantic import ValidationError

from app.config import REPO_ROOT
from app.seed.fixtures import Fixtures, load_fixture_file
from app.seed.manifest import render_manifest
from app.services.demo_identity import demo_code, hash_code, verify_code
from app.services.policy_config import PolicyRules, Tier, load_policy_rules

RULES_PATH = REPO_ROOT / "data" / "policy_rules.yaml"
SEED_PATH = REPO_ROOT / "data" / "seed" / "fixtures.json"


def raw_rules() -> dict:
    return yaml.safe_load(RULES_PATH.read_text())


def test_canonical_rules_match_spec_matrix():
    r = load_policy_rules(RULES_PATH)
    assert [r.tier(t).return_days for t in Tier] == [30, 60, 90]
    assert [r.tier(t).return_fee_cents for t in Tier] == [799, 0, 0]
    assert [r.tier(t).warranty_days for t in Tier] == [90, 180, 365]
    assert r.store_timezone == "America/New_York"
    assert r.returns.max_quantity_per_action == 1


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["membership"].pop("elite"),
        lambda d: d["membership"]["gold"].update(requires_active_contract=False),
        lambda d: d["membership"]["standard"].update(monthly_fee_cents=100),
        lambda d: d["membership"]["gold"].update(return_days=10),
        lambda d: d["membership"]["gold"].update(refund_business_days=[10, 5]),
        lambda d: d["membership"]["gold"].update(return_fee_cents=-1),
        lambda d: d.update(store_timezone="Mars/Olympus"),
        lambda d: d["returns"].update(unknown_flag=True),
    ],
)
def test_invalid_rules_rejected(mutate):
    d = raw_rules()
    mutate(d)
    with pytest.raises((ValidationError, ValueError)):
        PolicyRules.model_validate(d)


def test_fixture_integrity_and_targets():
    fx = load_fixture_file(SEED_PATH)
    orders = [o for c in fx.customers for o in c.orders]
    assert len(fx.customers) == 12 and len(fx.products) == 10 and len(orders) == 25
    assert all(c.email.endswith("@example.invalid") for c in fx.customers)
    assert {c.demo_key for c in fx.customers} >= {
        "alex-gold", "jordan-standard", "morgan-gold-expired", "taylor-elite", "casey-elite",
        "sam-standard", "riley-gold-suspended", "quinn-gold", "jamie-standard", "drew-gold",
    }  # fmt: skip


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["customers"][1]["orders"].append(copy.deepcopy(d["customers"][0]["orders"][0])),
        lambda d: d["customers"][0]["orders"][0]["items"][0].update(sku="NOPE-10"),
        lambda d: d["customers"][1].update(demo_key="alex-gold"),
        lambda d: d["customers"][10]["orders"][4]["items"][0].update(returned_qty=0),
        lambda d: d["customers"][0]["orders"][0].update(delivered=None),
        lambda d: d["customers"][1].update(
            contract={
                "id": "X",
                "status": "active",
                "starts": -1,
                "ends": None,
                "terms_version": "v",
            }
        ),  # fmt: skip
    ],
)
def test_invalid_fixtures_rejected(mutate):
    d = json.loads(SEED_PATH.read_text())
    mutate(d)
    with pytest.raises(ValidationError):
        Fixtures.model_validate(d)


def test_manifest_is_up_to_date():
    current = (SEED_PATH.parent / "MANIFEST.md").read_text()
    assert current == render_manifest(load_fixture_file(SEED_PATH)), (
        "run: cd backend && uv run python -m app.seed manifest"
    )


def test_demo_codes_are_secret_derived_and_hashed():
    a = demo_code("alex-gold", "secret-a")
    assert len(a) == 6 and a.isdigit()
    assert a == demo_code("alex-gold", "secret-a")
    assert a != demo_code("alex-gold", "secret-b") or a != demo_code("jordan-standard", "secret-a")
    stored = hash_code("CUS-001", a)
    assert a not in stored
    assert verify_code("CUS-001", a, stored)
    assert not verify_code("CUS-002", a, stored)
    assert not verify_code("CUS-001", "000000" if a != "000000" else "111111", stored)
