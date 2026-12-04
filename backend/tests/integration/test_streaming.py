"""Phase 4: event streaming semantics, SSE framing, cancellation, costs and the trace endpoint."""

import json

import httpx
import pytest

from app.config import Settings, get_settings
from app.llm.scripted import reply
from app.main import create_app

SUPPORTED = json.dumps(
    {
        "verdict": "supported",
        "claims": [],
        "unsupported_claims": [],
        "reason_code": "evidence_sufficient",
    }
)


def cite_first(prefix):
    def step(system, messages, tools):
        ids = [
            e["evidence_id"]
            for m in messages
            for r in m.tool_results
            for e in (json.loads(r.content).get("data") or {}).get("evidence", [])
        ]
        return reply(f"Here is the policy [{next(i for i in ids if i.startswith(prefix))}].")

    return step


def deltas(result):
    return [
        (e["payload"]["stream_mode"], e["payload"]["text"])
        for e in result.events
        if e["type"] == "response.delta"
    ]


def types(result):
    return [e["type"] for e in result.events]


async def test_safe_route_streams_raw_model_tokens(agent, make_session):
    sess, _ = await make_session("alex-gold", verified=False)
    coord, *_ = agent([reply("Hi there! How can I help today?")])
    r = await coord.handle_turn(sess, "hello")
    d = deltas(r)
    assert len(d) > 3 and {m for m, _ in d} == {"raw"}
    assert "".join(t for _, t in d) == "Hi there! How can I help today?"
    assert r.stream_mode == "raw" and r.usage["first_text_ms"] is not None
    assert types(r).index("response.delta") < types(r).index("response.completed")


async def test_preamble_before_tool_call_is_reset(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply("Let me check that.", ("get_membership", {})),
            reply("You're on the Gold plan."),
        ]
    )
    r = await coord.handle_turn(sess, "what plan am I on")
    t = types(r)
    assert t.index("response.reset") < t.index("tool.started")
    reset = next(e for e in r.events if e["type"] == "response.reset")["payload"]
    assert reset["reason"] == "tool_call"
    after = [e for e in r.events[t.index("response.reset") :] if e["type"] == "response.delta"]
    assert "".join(e["payload"]["text"] for e in after) == "You're on the Gold plan."


async def test_policy_answers_are_only_sent_after_verification(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply(
                "", ("retrieve_support_policy", {"query": "express shipping fee", "category": None})
            ),
            cite_first("SHP-002"),
        ],
        judge=[reply(SUPPORTED)],
    )
    r = await coord.handle_turn(sess, "How much is express shipping?")
    t = types(r)
    assert {m for m, _ in deltas(r)} == {"verified"}
    assert t.index("grounding.completed") < t.index("response.delta")
    assert "[" not in "".join(x for _, x in deltas(r))  # citation ids never streamed


async def test_failed_raw_check_resets_streamed_text(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent([reply("It will arrive in 3 days."), reply("Which order do you mean?")])
    r = await coord.handle_turn(sess, "when will it arrive")
    t = types(r)
    assert t.count("response.reset") == 1
    reset_at = t.index("response.reset")
    final = [e["payload"]["text"] for e in r.events[reset_at:] if e["type"] == "response.delta"]
    assert "".join(final) == "Which order do you mean?" == r.text


async def test_fixed_replies_use_verified_chunks(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply(
                "",
                (
                    "check_return_eligibility",
                    {
                        "item_id": "ITM-001",
                        "unworn_outdoors": True,
                        "undamaged": True,
                        "original_packaging": True,
                    },
                ),
            ),
            reply("Expected refund $129.00, last day 2026-12-17. Reply yes to confirm."),
        ]
    )
    r1 = await coord.handle_turn(sess, "return ITM-001, unworn, undamaged, boxed")
    assert {m for m, _ in deltas(r1)} == {"verified"}  # action-bearing: no raw tokens
    r2 = await coord.handle_turn(sess, "yes")
    assert {m for m, _ in deltas(r2)} == {"verified"}
    assert "".join(x for _, x in deltas(r2)) == r2.text


async def test_cancel_stops_turn_and_records_interruption(agent, make_session, pool):
    sess, _ = await make_session("alex-gold")
    holder = {}

    def cancel_then_reply(system, messages, tools):
        holder["coord"].cancel_active(sess.id)
        return reply("", ("get_membership", {}))

    coord, *_ = agent([cancel_then_reply])
    holder["coord"] = coord
    r = await coord.handle_turn(sess, "slow request")
    assert r.status == "interrupted" and r.outcome == "cancelled"
    assert "turn.cancelled" in types(r) and "response.completed" not in types(r)
    assert r.tool_calls == []  # cancelled before any tool ran
    assert coord.cancel_active(sess.id) is False  # nothing running any more
    async with pool.acquire() as c:
        status = await c.fetchval(
            "select status from messages where session_id=$1 and role='assistant'", sess.id
        )
        assert status == "interrupted"


async def test_costs_use_price_table_and_unknown_models_are_unavailable(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent([reply("Hello!")], planner_model="claude-opus-5-5")
    r = await coord.handle_turn(sess, "hi")
    step = next(e for e in r.events if e["type"] == "step.completed")["payload"]
    assert step["cost_usd"] == pytest.approx((100 * 4 + 20 * 20) / 1e6)
    assert step["pricing_version"] == "2026-11-03"
    assert step["request"]["messages"][-1] == {"role": "user", "text": "hi"}
    assert (
        "SoleStreet" in step["request"]["system"] and "get_membership" in step["request"]["tools"]
    )
    assert r.usage["cost_usd"] == step["cost_usd"]
    coord2, *_ = agent([reply("Hello!")], planner_model="some-unpriced-model")
    r2 = await coord2.handle_turn(sess, "hi again")
    assert r2.usage["cost_usd"] is None and r2.usage["input_tokens"] == 100


def parse_sse(text: str) -> list[dict]:
    out = []
    for block in text.split("\n\n"):
        fields = {}
        for line in block.splitlines():
            if line.startswith(":") or ":" not in line:
                continue
            k, v = line.split(":", 1)
            fields[k] = v.lstrip(" ")
        if "event" in fields:
            out.append(
                {
                    "event": fields["event"],
                    "id": fields.get("id"),
                    "data": json.loads(fields["data"]),
                }
            )
    return out


async def test_sse_endpoint_and_turn_traces(schema_dsn, agent, make_session):
    sess, token = await make_session("alex-gold")
    coord, *_ = agent([reply("", ("get_membership", {})), reply("You're on the Gold plan.")])
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, database_url=schema_dsn, app_secret="test-secret"
    )
    app.state.coordinator = coord
    auth = {"authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/v1/chat/stream", json={"message": "my plan?"}, headers=auth)
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["x-accel-buffering"] == "no"
        events = parse_sse(r.text)
        names = [e["event"] for e in events]
        assert names[0] == "turn.started" and names[-1] == "turn.completed"
        assert names.index("tool.completed") < names.index("response.completed")
        assert [int(e["id"]) for e in events] == [e["data"]["seq"] for e in events]
        assert sorted(int(e["id"]) for e in events) == [int(e["id"]) for e in events]

        traces = (await c.get("/api/v1/sessions/me/turns", headers=auth)).json()["turns"]
        assert traces[-1]["user_text"] == "my plan?"
        assert [e["type"] for e in traces[-1]["events"]] == names

        assert (await c.post("/api/v1/chat/cancel", headers=auth)).json() == {"cancelled": False}
        other_sess, other_token = await make_session("jordan-standard")
        other = (
            await c.get(
                "/api/v1/sessions/me/turns", headers={"authorization": f"Bearer {other_token}"}
            )
        ).json()
        assert other["turns"] == []  # traces are session-scoped
    from app.db.pool import close_pool

    await close_pool(app.state)
