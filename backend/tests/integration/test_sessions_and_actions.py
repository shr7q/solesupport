import asyncio
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.services import action_service
from app.services.action_service import ActionError
from app.services.demo_identity import demo_code
from app.services.policy_config import load_policy_rules

RULES = load_policy_rules()
NOW = datetime(2026, 12, 2, 12, tzinfo=ZoneInfo("America/New_York")).astimezone(UTC)


# --- sessions API ---------------------------------------------------------------------------


def _client(make_client, dsn):
    return make_client(database_url=dsn, app_secret="test-secret")


async def test_session_lifecycle_and_verification(schema_dsn, seeded, make_client):
    with _client(make_client, schema_dsn) as c:
        profiles = c.get("/api/v1/demo/profiles").json()["profiles"]
        assert {
            "demo_key": "alex-gold",
            "display_name": "Alex Rivera",
            "subscription_tier": "gold",
            "contract_status": "active",
        } in profiles
        r = c.post("/api/v1/sessions", json={"demo_key": "alex-gold"})
        assert r.status_code == 201
        body = r.json()
        auth = {"authorization": f"Bearer {body['token']}"}
        assert body["demo_verification"]["code"] == demo_code("alex-gold", "test-secret")
        assert "Demo only" in body["demo_verification"]["label"]
        assert c.get("/api/v1/sessions/me", headers=auth).json()["verified"] is False
        bad = c.post("/api/v1/sessions/verify", json={"code": "000000"}, headers=auth)
        assert bad.status_code == 400 and bad.json()["error"]["code"] == "verification_failed"
        ok = c.post(
            "/api/v1/sessions/verify",
            json={"code": body["demo_verification"]["code"]},
            headers=auth,
        )
        assert ok.json() == {"verified": True, "customer_name": "Alex Rivera"}
        assert c.get("/api/v1/sessions/me", headers=auth).json()["verified"] is True
        # The token is stored hashed only.
        assert (
            await seeded.fetchval(
                "select count(*) from sessions where token_hash = $1", body["token"]
            )
            == 0
        )


async def test_verification_locks_after_max_attempts(schema_dsn, seeded, make_client):
    with _client(make_client, schema_dsn) as c:
        token = c.post("/api/v1/sessions", json={"demo_key": "jordan-standard"}).json()["token"]
        auth = {"authorization": f"Bearer {token}"}
        for _ in range(5):
            c.post("/api/v1/sessions/verify", json={"code": "111111"}, headers=auth)
        right = demo_code("jordan-standard", "test-secret")
        r = c.post("/api/v1/sessions/verify", json={"code": right}, headers=auth)
        assert r.status_code == 429 and r.json()["error"]["code"] == "verification_locked"


async def test_one_profiles_code_does_not_verify_another(schema_dsn, seeded, make_client):
    with _client(make_client, schema_dsn) as c:
        token = c.post("/api/v1/sessions", json={"demo_key": "jordan-standard"}).json()["token"]
        alex_code = demo_code("alex-gold", "test-secret")
        r = c.post(
            "/api/v1/sessions/verify",
            json={"code": alex_code},
            headers={"authorization": f"Bearer {token}"},
        )
        assert r.status_code == 400


async def test_bad_and_expired_tokens_rejected(schema_dsn, seeded, make_client):
    with _client(make_client, schema_dsn) as c:
        assert c.get("/api/v1/sessions/me").status_code == 401
        assert (
            c.get("/api/v1/sessions/me", headers={"authorization": "Bearer nope"}).status_code
            == 401
        )
        token = c.post("/api/v1/sessions", json={"demo_key": "alex-gold"}).json()["token"]
        await seeded.execute("update sessions set expires_at = now() - interval '1 minute'")
        r = c.get("/api/v1/sessions/me", headers={"authorization": f"Bearer {token}"})
        assert r.status_code == 401 and r.json()["error"]["code"] == "session_expired"
        assert c.post("/api/v1/sessions", json={"demo_key": "nobody"}).status_code == 404


# --- action service -------------------------------------------------------------------------


async def quote(pool, sess, item="ITM-001", attested=True, now=NOW):
    async with pool.acquire() as c:
        return await action_service.prepare_return_quote(
            c,
            session_id=sess.id,
            customer_id=sess.verified_customer_id,
            item_id=item,
            condition_attested=attested,
            now=now,
            rules=RULES,
        )


async def execute(pool, sess, now=NOW, pending_id=None, fault=False):
    async with pool.acquire() as c:
        return await action_service.execute_return(
            c,
            session_id=sess.id,
            customer_id=sess.verified_customer_id,
            now=now,
            rules=RULES,
            pending_id=pending_id,
            contract_fault=fault,
        )


async def test_quote_then_confirm_creates_exactly_one_return(pool, make_session):
    sess, _ = await make_session("alex-gold")
    q = await quote(pool, sess)
    assert q.eligibility.eligible and q.pending["expected_refund_cents"] == 12900
    receipt = await execute(pool, sess)
    assert receipt["duplicate"] is False and receipt["refund_status"] == "pending_inspection"
    again = await execute(pool, sess, pending_id=q.pending["pending_action_id"])
    assert again["duplicate"] is True and again["return_id"] == receipt["return_id"]
    async with pool.acquire() as c:
        assert (
            await c.fetchval("select count(*) from return_requests where order_item_id='ITM-001'")
            == 1
        )
        r = await c.fetchrow(
            "select status, amount_cents from refunds where return_id=$1", receipt["return_id"]
        )
        assert (r["status"], r["amount_cents"]) == ("pending_inspection", 12900)


async def test_concurrent_confirmations_produce_one_return(pool, make_session):
    sess, _ = await make_session("alex-gold")
    await quote(pool, sess, "ITM-002")
    results = await asyncio.gather(*(execute(pool, sess) for _ in range(4)), return_exceptions=True)
    receipts = [r for r in results if isinstance(r, dict)]
    assert len(receipts) == 4, results
    assert len({r["return_id"] for r in receipts}) == 1
    assert sum(not r["duplicate"] for r in receipts) == 1
    async with pool.acquire() as c:
        assert (
            await c.fetchval("select count(*) from return_requests where order_item_id='ITM-002'")
            == 1
        )


async def test_no_confirmation_no_write(pool, make_session):
    sess, _ = await make_session("alex-gold")
    with pytest.raises(ActionError) as ei:
        await execute(pool, sess)
    assert ei.value.code == "CONFIRMATION_REQUIRED"
    q = await quote(pool, sess, attested=None)  # condition not attested: no pending quote
    assert q.eligibility.decision == "needs_attestation" and q.pending is None
    async with pool.acquire() as c:
        assert (
            await c.fetchval("select count(*) from return_requests where customer_id='CUS-001'")
            == 0
        )


async def test_expired_quote_is_refused(pool, make_session):
    sess, _ = await make_session("alex-gold")
    await quote(pool, sess)
    with pytest.raises(ActionError) as ei:
        await execute(pool, sess, now=NOW + timedelta(seconds=RULES.confirmation_ttl_seconds + 1))
    assert ei.value.code == "CONFIRMATION_EXPIRED"
    async with pool.acquire() as c:
        assert await c.fetchval("select status from pending_actions") == "expired"


async def test_changed_contract_invalidates_quote(pool, make_session):
    """Agreement suspended between quote and confirmation: Standard fee now applies, so the
    old quote is superseded and a fresh one must be confirmed."""
    sess, _ = await make_session("drew-gold")
    q = await quote(pool, sess, "ITM-018")
    assert q.pending["expected_refund_cents"] == 9500
    async with pool.acquire() as c:
        await c.execute("update contracts set status = 'suspended' where id = 'CTR-010'")
    with pytest.raises(ActionError) as ei:
        await execute(pool, sess)
    assert ei.value.code == "QUOTE_CHANGED"
    new = ei.value.data["pending_action"]
    assert new["expected_refund_cents"] == 9500 - 799 and new["effective_tier"] == "standard"
    receipt = await execute(pool, sess)
    assert receipt["expected_refund_cents"] == 8701


async def test_unknown_contract_blocks_write(pool, make_session):
    sess, _ = await make_session("alex-gold")
    await quote(pool, sess, "ITM-003")
    with pytest.raises(ActionError) as ei:
        await execute(pool, sess, fault=True)
    assert ei.value.code == "CONTRACT_LOOKUP_UNAVAILABLE" and ei.value.retryable
    async with pool.acquire() as c:
        assert await c.fetchval("select status from pending_actions") == "pending"
        assert (
            await c.fetchval("select count(*) from return_requests where order_item_id='ITM-003'")
            == 0
        )


async def test_new_quote_supersedes_old_and_cross_session_is_rejected(pool, make_session):
    sess, _ = await make_session("alex-gold")
    first = await quote(pool, sess, "ITM-001")
    second = await quote(pool, sess, "ITM-002")
    assert second.superseded == [first.pending["pending_action_id"]]
    with pytest.raises(ActionError) as ei:
        await execute(pool, sess, pending_id=first.pending["pending_action_id"])
    assert ei.value.code == "QUOTE_CHANGED"
    other, _ = await make_session("alex-gold")  # another session of the same customer
    with pytest.raises(ActionError) as ei:
        await execute(pool, other, pending_id=second.pending["pending_action_id"])
    assert ei.value.code == "CONFIRMATION_REQUIRED"


async def test_cannot_quote_another_customers_item(pool, make_session):
    jordan, _ = await make_session("jordan-standard")
    with pytest.raises(ActionError) as ei:
        await quote(pool, jordan, "ITM-001")  # Alex's item
    assert ei.value.code == "NOT_FOUND"


async def test_confirm_endpoint_and_receipt_restore(schema_dsn, pool, make_session, make_client):
    sess, token = await make_session("alex-gold")
    q = await quote(pool, sess, "ITM-001", now=datetime.now(UTC))
    auth = {"authorization": f"Bearer {token}"}
    with make_client(database_url=schema_dsn, app_secret="test-secret") as c:
        r = c.post(f"/api/v1/actions/{q.pending['pending_action_id']}/confirm", headers=auth)
        assert r.status_code == 200, r.text
        rid = r.json()["receipt"]["return_id"]
        dup = c.post(f"/api/v1/actions/{q.pending['pending_action_id']}/confirm", headers=auth)
        assert dup.json()["receipt"]["return_id"] == rid and dup.json()["receipt"]["duplicate"]
        me = c.get("/api/v1/sessions/me", headers=auth).json()
        assert me["receipts"][0]["return_id"] == rid and me["pending_action"] is None
        assert "Confirm button" in me["messages"][-1]["content"]
        missing = c.post("/api/v1/actions/ACT-nope/cancel", headers=auth)
        assert missing.status_code == 404
