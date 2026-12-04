from datetime import date

import asyncpg
import pytest

from app.config import REPO_ROOT
from app.seed.fixtures import DemoClock, load_fixture_file, load_fixtures
from app.services.demo_identity import demo_code, verify_code
from app.services.policy_config import load_policy_rules

RULES = load_policy_rules()
BASE_DATE = date(2026, 12, 2)


async def test_seed_loads_curated_dataset(seeded):
    c = seeded
    assert await c.fetchval("select count(*) from customers") == 12
    assert await c.fetchval("select count(*) from orders") == 25
    assert await c.fetchval("select count(*) from shipments") == 25
    row = await c.fetchrow(
        """
        select o.order_number, i.sku, i.paid_unit_cents, m.tier, k.status,
               (now() at time zone 'America/New_York')::date as today,
               (o.delivered_at at time zone 'America/New_York')::date as delivered
        from orders o join order_items i on i.order_id = o.id
        join memberships m on m.customer_id = o.customer_id
        join contracts k on k.membership_id = m.id
        where o.order_number = 'SS-10482'
        """
    )
    assert (row["sku"], row["paid_unit_cents"], row["tier"], row["status"]) == (
        "VEL-CLOUD-10", 12900, "gold", "active",
    )  # fmt: skip
    # Taylor's delayed order has an ETA of base date + 1 and no delivery date.
    eta = await c.fetchrow(
        "select s.status, s.eta_start, o.delivered_at from shipments s"
        " join orders o on o.id = s.order_id where o.order_number = 'SS-10510'"
    )
    assert eta["status"] == "delayed" and eta["delivered_at"] is None
    assert str(eta["eta_start"]) == "2026-12-03"
    no_eta = await c.fetchval(
        "select eta_start from shipments s join orders o on o.id = s.order_id"
        " where o.order_number = 'SS-10511'"
    )
    assert no_eta is None


async def test_verification_hash_stored_not_code(seeded):
    stored = await seeded.fetchval(
        "select verification_secret_hash from customers where id='CUS-001'"
    )
    code = demo_code("alex-gold", "test-secret")
    assert code not in stored
    assert verify_code("CUS-001", code, stored)


async def test_db_constraints_reject_bad_money_and_duplicate_open_return(seeded):
    c = seeded
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute("update order_items set paid_unit_cents = -1 where id = 'ITM-001'")
    # ITM-023 already has an open return in the fixtures.
    with pytest.raises(asyncpg.UniqueViolationError):
        await c.execute(
            "insert into return_requests (order_item_id, customer_id, quantity, status,"
            " expected_refund_cents, fee_cents, policy_version, idempotency_key)"
            " values ('ITM-023', 'CUS-011', 1, 'awaiting_item', 100, 0, '1.0', 'k-dup')"
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await c.execute("update customers set email = 'real@gmail.com' where id = 'CUS-001'")


async def test_reload_restores_fixtures_after_actions(seeded):
    """The demo reset: action records are removed, fixture rows restored, nothing duplicated."""
    c = seeded
    await c.execute(
        "insert into return_requests (id, order_item_id, customer_id, quantity, status,"
        " expected_refund_cents, fee_cents, policy_version, idempotency_key)"
        " values ('RTN-DEMO', 'ITM-001', 'CUS-001', 1, 'awaiting_item', 12900, 0, '1.0', 'k1')"
    )
    await c.execute("insert into refunds (return_id, amount_cents) values ('RTN-DEMO', 12900)")
    await c.execute("update inventory set available_qty = 0 where sku = 'VEL-CLOUD-11'")
    fx = load_fixture_file(REPO_ROOT / "data" / "seed" / "fixtures.json")
    counts = await load_fixtures(
        c, fx, clock=DemoClock(BASE_DATE, RULES.tz), rules=RULES, app_secret="test-secret"
    )
    assert counts["return_requests"] == 2 and counts["refunds"] == 1
    assert await c.fetchval("select count(*) from return_requests where id = 'RTN-DEMO'") == 0
    assert await c.fetchval("select available_qty from inventory where sku='VEL-CLOUD-11'") == 5


async def test_admin_reset_endpoint_requires_token(schema_dsn, seeded, make_client):
    with make_client(
        database_url=schema_dsn, admin_token="adm-token", demo_base_date="2026-12-02"
    ) as client:
        await _exercise_reset(client, seeded)
    with make_client(database_url=schema_dsn) as off:
        r = off.post("/api/v1/admin/reset-demo", headers={"authorization": "Bearer x"})
        assert r.status_code == 404  # no configured token: endpoint does not exist


async def _exercise_reset(client, seeded):
    assert client.post("/api/v1/admin/reset-demo").status_code == 401
    r = client.post("/api/v1/admin/reset-demo", headers={"authorization": "Bearer wrong"})
    assert r.status_code == 401 and "adm-token" not in r.text
    await seeded.execute("delete from refunds")
    r = client.post("/api/v1/admin/reset-demo", headers={"authorization": "Bearer adm-token"})
    assert r.status_code == 200, r.text
    assert r.json()["rows"]["refunds"] == 1
    assert r.json()["base_date"] == "2026-12-02"
