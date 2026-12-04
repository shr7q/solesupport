"""Phase 6: rate limits and the daily spend cap (chat and voice)."""

import json
import uuid

import pytest

from app.core import turn_coordinator
from app.core.errors import AppError
from app.core.limits import BUDGET_MESSAGE
from app.core.turn_coordinator import run_turn
from app.llm.scripted import reply


async def test_per_session_message_rate_limit(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, _, _ = agent(
        [reply("One."), reply("Two."), reply("Three.")], rate_limit_messages_per_minute=2
    )
    await coord.handle_turn(sess, "hi")
    await coord.handle_turn(sess, "hi again")
    with pytest.raises(AppError) as ei:
        await coord.handle_turn(sess, "and again")
    assert ei.value.code == "rate_limited" and ei.value.status == 429
    assert "seconds" in ei.value.message
    other, _ = await make_session("jordan-standard")  # limits are per session
    assert (await coord.handle_turn(other, "hi")).text == "Three."


async def _record_spend(pool, session_id, usd):
    async with pool.acquire() as c:
        await c.execute(
            "insert into trace_events (session_id, turn_id, seq, type, sanitized_payload)"
            " values ($1, $2, 1, 'turn.completed', $3::jsonb)",
            session_id,
            uuid.uuid4(),
            json.dumps({"usage": {"cost_usd": usd}}),
        )


async def test_daily_budget_stops_new_turns_for_chat_and_voice(agent, make_session, pool):
    sess, _ = await make_session("alex-gold")
    coord, planner, _ = agent([reply("Hello.")], daily_budget_usd=1.0)
    await _record_spend(pool, sess.id, 0.6)
    assert (await coord.handle_turn(sess, "hi")).text == "Hello."  # under the cap
    await _record_spend(pool, sess.id, 0.5)  # now 1.1 >= 1.0
    with pytest.raises(AppError) as ei:
        await coord.handle_turn(sess, "hi")
    assert ei.value.code == "daily_budget_reached"
    assert len(planner.requests) == 1  # no model call once the cap is hit
    turn_coordinator.configure(coord)
    try:
        spoken = "".join([c async for c in run_turn(str(sess.id), "hi", modality="voice")])
    finally:
        turn_coordinator.configure(None)
    assert spoken == BUDGET_MESSAGE


async def test_budget_zero_disables_the_cap(agent, make_session, pool):
    sess, _ = await make_session("alex-gold")
    coord, _, _ = agent([reply("Hello.")], daily_budget_usd=0)
    await _record_spend(pool, sess.id, 999)
    assert (await coord.handle_turn(sess, "hi")).text == "Hello."


def test_session_creation_is_limited_per_client_ip(schema_dsn, seeded, make_client):
    with make_client(
        database_url=schema_dsn, app_secret="test-secret", rate_limit_sessions_per_hour=2
    ) as c:
        codes = [
            c.post("/api/v1/sessions", json={"demo_key": "alex-gold"}).status_code for _ in range(3)
        ]
        assert codes == [201, 201, 429]
        body = c.post("/api/v1/sessions", json={"demo_key": "alex-gold"}).json()
        assert body["error"]["code"] == "rate_limited"


def test_forwarded_ip_is_used_only_behind_a_trusted_proxy(schema_dsn, seeded, make_client):
    def statuses(trust: bool) -> list[int]:
        with make_client(
            database_url=schema_dsn,
            app_secret="test-secret",
            rate_limit_sessions_per_hour=1,
            trust_proxy_headers=trust,
        ) as c:
            return [
                c.post(
                    "/api/v1/sessions",
                    json={"demo_key": "alex-gold"},
                    headers={"x-forwarded-for": f"203.0.113.{i}"},
                ).status_code
                for i in range(2)
            ]

    assert statuses(trust=True) == [201, 201]  # different real clients
    assert statuses(trust=False) == [201, 429]  # spoofed header ignored: same peer
