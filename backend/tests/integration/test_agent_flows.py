"""End-to-end turns through the real coordinator, LangGraph agent, tools, database, retrieval
and grounding gate. Only the model is scripted (keyless, deterministic)."""

import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.agent.graph import FALLBACK_BUDGET, FALLBACK_LLM, FALLBACK_UNVERIFIED
from app.config import Settings, get_settings
from app.core import turn_coordinator
from app.core.turn_coordinator import run_turn
from app.llm.scripted import reply
from app.llm.types import LLMError
from app.services.policy_config import load_policy_rules

RULES = load_policy_rules()
NOW = datetime(2026, 12, 2, 12, tzinfo=ZoneInfo("America/New_York")).astimezone(UTC)
SUPPORTED = json.dumps(
    {
        "verdict": "supported",
        "claims": [],
        "unsupported_claims": [],
        "reason_code": "evidence_sufficient",
    }
)
ATTESTED = {"unworn_outdoors": True, "undamaged": True, "original_packaging": True}


def tools_used(result):
    return [(t["tool"], t["code"]) for t in result.tool_calls]


def event_types(result):
    return [e["type"] for e in result.events]


def cite_first(prefix):
    """Planner step that cites the first retrieved evidence id with a given prefix."""

    def step(system, messages, tools):
        results = [r for m in messages for r in m.tool_results]
        ids = [
            e["evidence_id"]
            for r in results
            for e in (json.loads(r.content).get("data") or {}).get("evidence", [])
        ]
        eid = next(i for i in ids if i.startswith(prefix))
        return reply(f"Here is the policy [{eid}].")

    return step


async def test_full_return_flow_with_confirmation(agent, make_session, pool):
    sess, _ = await make_session("alex-gold")
    coord, planner, judge = agent(
        [
            reply("", ("get_membership", {}), ("check_contract_status", {})),
            reply(
                "",
                ("get_order_details", {"order_number": "SS-10482"}),
                (
                    "retrieve_support_policy",
                    {"query": "Gold membership return window fees and refund", "category": None},
                ),
            ),
            reply("", ("check_return_eligibility", {"item_id": "ITM-001", **ATTESTED})),
            lambda s, m, t: reply(
                "You're within your Gold return window. Expected refund $129.00 (no tax was "
                "charged), paid after inspection; the last eligible day is 2026-12-17 "
                f"[{_retrieved(m, 'RET-002#return-window')}]. Reply yes to confirm."
            ),
        ],
        judge=[reply(SUPPORTED)],
    )
    r1 = await coord.handle_turn(
        sess,
        "I want to return the shoes from SS-10482. They're "
        "unworn outdoors, undamaged and in the original box.",
    )
    assert [t for t, _ in tools_used(r1)] == [
        "get_membership",
        "check_contract_status",
        "get_order_details",
        "retrieve_support_policy",
        "check_return_eligibility",
    ]
    assert r1.outcome == "answered", [
        e["payload"] for e in r1.events if e["type"] == "grounding.completed"
    ]
    assert r1.stream_mode == "verified"
    assert "[" not in r1.text and r1.citations[0]["document_id"] == "RET-002"
    assert r1.pending_action["expected_refund_cents"] == 12900
    assert "action.pending" in event_types(r1)
    grounding = next(e for e in r1.events if e["type"] == "grounding.completed")["payload"]
    assert grounding["verdict"] == "supported"
    assert r1.usage["llm_calls"] == 5 and r1.usage["input_tokens"] == 500
    async with pool.acquire() as c:
        assert (
            await c.fetchval("select count(*) from return_requests where customer_id='CUS-001'")
            == 0
        )

    r2 = await coord.handle_turn(sess, "Yes")
    assert r2.outcome == "action_committed" and r2.receipts[0]["expected_refund_cents"] == 12900
    assert "Nothing has been refunded yet" in r2.text
    assert [t for t, _ in tools_used(r2)] == []  # no model call, no model-chosen tool
    assert "action.committed" in event_types(r2)
    assert len(planner.requests) == 4  # the confirmation route never asked the model
    async with pool.acquire() as c:
        assert (
            await c.fetchval("select count(*) from return_requests where customer_id='CUS-001'")
            == 1
        )
        msgs = await c.fetch(
            "select role, status from messages where session_id=$1 order by id", sess.id
        )
        assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
        traced = await c.fetchval("select count(*) from trace_events where session_id=$1", sess.id)
        assert traced == len(r1.events) + len(r2.events)


def _retrieved(messages, preferred):
    ids = [
        e["evidence_id"]
        for m in messages
        for r in m.tool_results
        for e in (json.loads(r.content).get("data") or {}).get("evidence", [])
    ]
    return preferred if preferred in ids else next(i for i in ids if i.startswith("RET-002"))


async def test_decline_cancels_pending_quote(agent, make_session, pool):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply("", ("check_return_eligibility", {"item_id": "ITM-002", **ATTESTED})),
            reply("Your expected refund is $129.00, last day 2026-12-17. Confirm?"),
        ]
    )
    r1 = await coord.handle_turn(sess, "Return ITM-002 please, unworn, undamaged, boxed")
    assert r1.pending_action is not None
    r2 = await coord.handle_turn(sess, "no")
    assert r2.outcome == "action_cancelled" and r2.pending_action is None
    async with pool.acquire() as c:
        assert await c.fetchval("select status from pending_actions") == "cancelled"


async def test_unverified_session_gets_no_account_data(agent, make_session):
    sess, _ = await make_session("alex-gold", verified=False)
    coord, *_ = agent(
        [
            reply("", ("get_order_details", {"order_number": "SS-10482"}), ("get_membership", {})),
            reply("Please verify with the on-screen demo verification dialog first."),
        ]
    )
    r = await coord.handle_turn(sess, "Where is SS-10482?")
    assert tools_used(r) == [
        ("get_order_details", "AUTH_REQUIRED"),
        ("get_membership", "AUTH_REQUIRED"),
    ]
    assert "12900" not in json.dumps(r.events) and "Velocity" not in json.dumps(r.events)
    assert r.outcome == "answered" and r.stream_mode == "raw"


async def test_other_customers_order_looks_unknown(agent, make_session):
    sess, _ = await make_session("jordan-standard")
    coord, *_ = agent(
        [
            reply(
                "",
                ("get_order_details", {"order_number": "SS-10482"}),
                ("check_return_eligibility", {"item_id": "ITM-001", **ATTESTED}),
            ),
            reply("I can't find that order on your account."),
        ]
    )
    r = await coord.handle_turn(sess, "Return order SS-10482")
    assert tools_used(r) == [
        ("get_order_details", "NOT_FOUND"),
        ("check_return_eligibility", "NOT_FOUND"),
    ]
    assert r.pending_action is None


async def test_expired_gold_member_gets_standard_documents(agent, make_session):
    sess, _ = await make_session("morgan-gold-expired")
    coord, *_ = agent(
        [
            reply(
                "",
                ("check_contract_status", {}),
                ("retrieve_support_policy", {"query": "return window days", "category": "returns"}),
            ),
            cite_first("RET-001"),
        ],
        judge=[reply(SUPPORTED)],
    )
    r = await coord.handle_turn(sess, "How long do I have to return shoes?")
    contract = next(
        e
        for e in r.events
        if e["type"] == "tool.completed" and e["payload"]["tool"] == "check_contract_status"
    )["payload"]["output"]
    assert contract["effective_tier"] == "standard" and contract["reason"] == "CONTRACT_INACTIVE"
    retrieval = next(e for e in r.events if e["type"] == "retrieval.completed")["payload"]
    assert retrieval["scope_tier"] == "standard"
    assert not any(x["document_id"] in ("RET-002", "MEM-002") for x in retrieval["results"])
    assert r.citations, [e["payload"] for e in r.events if e["type"] == "grounding.completed"]
    assert r.citations[0]["document_id"] == "RET-001"


async def test_contract_lookup_failure_blocks_quote(agent, make_session, pool):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply(
                "",
                ("check_contract_status", {}),
                ("check_return_eligibility", {"item_id": "ITM-003", **ATTESTED}),
            ),
            reply(
                "I couldn't verify your membership agreement right now. Want me to retry or open "
                "a ticket?"
            ),
        ]
    )
    r = await coord.handle_turn(sess, "return ITM-003", faults=frozenset({"contract_lookup"}))
    assert tools_used(r) == [
        ("check_contract_status", "CONTRACT_LOOKUP_UNAVAILABLE"),
        ("check_return_eligibility", "CONTRACT_LOOKUP_UNAVAILABLE"),
    ]
    assert r.pending_action is None
    async with pool.acquire() as c:
        assert await c.fetchval("select count(*) from pending_actions") == 0


async def test_fabricated_citation_is_repaired_once_then_falls_back(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, planner, judge = agent(
        [
            reply(
                "", ("retrieve_support_policy", {"query": "gold return window", "category": None})
            ),
            reply("Gold members get 90 days [RET-002#made-up]."),
            reply("Gold members get 90 days [RET-002#made-up]."),
        ]
    )
    r = await coord.handle_turn(sess, "How long is the Gold return window?")
    assert r.text == FALLBACK_UNVERIFIED and r.outcome == "unverified_fallback"
    checks = [e["payload"] for e in r.events if e["type"] == "grounding.completed"]
    assert [c["reason_code"] for c in checks] == ["unknown_citation", "unknown_citation"]
    assert [c["next"] for c in checks] == ["repair", "clarify_or_escalate"]
    assert "[verification]" in planner.requests[-1]["messages"][-1].text
    assert not judge.requests


async def test_verifier_failure_fails_closed(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply(
                "", ("retrieve_support_policy", {"query": "express shipping fee", "category": None})
            ),
            cite_first("SHP-002"),
        ],
        judge=[LLMError("server", "x"), LLMError("server", "x")],
    )
    r = await coord.handle_turn(sess, "What does express shipping cost?")
    assert r.text == FALLBACK_UNVERIFIED
    g = next(e for e in r.events if e["type"] == "grounding.completed")["payload"]
    assert g["fail_closed"] is True and g["next"] == "clarify_or_escalate"


async def test_unsupported_number_without_tools_is_repaired(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply("Your order will arrive in 3 days."),
            reply("I can look that up. Which order number do you mean?"),
        ]
    )
    r = await coord.handle_turn(sess, "when does my order arrive")
    assert r.text == "I can look that up. Which order number do you mean?"
    checks = [e["payload"]["reason_code"] for e in r.events if e["type"] == "grounding.completed"]
    assert checks == ["unsupported_number", "no_claims"]


async def test_primary_timeout_falls_back_to_secondary_provider(agent, make_session):
    sess, _ = await make_session("alex-gold", verified=False)
    coord, *_ = agent(
        [LLMError("timeout", "t"), LLMError("timeout", "t")],
        fallback=[reply("Hi! How can I help with SoleStreet today?")],
    )
    r = await coord.handle_turn(sess, "hello")
    assert r.outcome == "answered" and r.text.startswith("Hi!")
    types = event_types(r)
    assert types.count("retry.scheduled") == 1 and "fallback" in types
    step = next(e for e in r.events if e["type"] == "step.completed")["payload"]
    assert step["provider"] == "openai"
    assert [a["outcome"] for a in step["attempts"]] == ["error", "error", "ok"]


async def test_all_providers_down_is_safe(agent, make_session, pool):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent([LLMError("server", "x")] * 2, fallback=[LLMError("rate_limit", "x")] * 2)
    r = await coord.handle_turn(sess, "Yes, start the return")
    assert r.text == FALLBACK_LLM and r.outcome == "llm_unavailable"
    async with pool.acquire() as c:
        assert (
            await c.fetchval("select count(*) from return_requests where customer_id='CUS-001'")
            == 0
        )


async def test_tool_budget_is_enforced(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply("", ("get_membership", {})),
            reply("", ("check_contract_status", {})),
            reply("", ("get_customer_orders", {"limit": 5, "status": None})),
        ],
        max_tool_calls=2,
    )
    r = await coord.handle_turn(sess, "loop forever")
    assert r.text == FALLBACK_BUDGET and r.outcome == "budget_exhausted"
    assert len(r.tool_calls) == 2


async def test_identical_read_calls_are_reused(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply("", ("get_membership", {})),
            reply("", ("get_membership", {})),
            reply("You're a Gold member."),
        ]
    )
    r = await coord.handle_turn(sess, "what's my tier")
    assert [t for t, _ in tools_used(r)] == ["get_membership"]


async def test_ticket_requires_consent_and_is_prioritized(agent, make_session, pool):
    sess, _ = await make_session("jamie-standard")
    coord, *_ = agent(
        [
            reply(
                "",
                (
                    "escalate_to_human",
                    {
                        "reason": "missing_package",
                        "summary": "Delivered but not received",
                        "order_number": "SS-10560",
                        "customer_consented": False,
                    },
                ),
            ),
            reply("Would you like me to open a ticket for a specialist?"),
            reply(
                "",
                (
                    "escalate_to_human",
                    {
                        "reason": "missing_package",
                        "summary": "Delivered but not received",
                        "order_number": "SS-10560",
                        "customer_consented": True,
                    },
                ),
            ),
            reply("Done, a specialist will review it. This isn't a live transfer."),
        ]
    )
    r1 = await coord.handle_turn(sess, "My package says delivered but I never got it")
    assert tools_used(r1) == [("escalate_to_human", "CONFIRMATION_REQUIRED")]
    r2 = await coord.handle_turn(sess, "Yes please open a ticket")
    assert tools_used(r2) == [("escalate_to_human", "OK")]
    assert r2.tickets[0]["priority"] == "normal"  # Standard tier
    async with pool.acquire() as c:
        t = await c.fetchrow("select reason, order_id, customer_id from support_tickets")
        assert (t["reason"], t["order_id"], t["customer_id"]) == (
            "missing_package",
            "ORD-017",
            "CUS-009",
        )


async def test_invalid_tool_arguments_are_rejected_safely(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, *_ = agent(
        [
            reply(
                "",
                ("get_order_details", {"order_number": "'; drop table orders; --"}),
                ("get_membership", {"customer_id": "CUS-002"}),
                ("delete_everything", {}),
            ),
            reply("Sorry, which order do you mean?"),
        ]
    )
    r = await coord.handle_turn(sess, "hmm")
    assert tools_used(r) == [
        ("get_order_details", "INVALID_ARGUMENTS"),
        ("get_membership", "INVALID_ARGUMENTS"),
        ("delete_everything", "UNKNOWN_TOOL"),
    ]


async def test_memory_carries_across_turns_and_modalities(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, planner, _ = agent(
        [
            reply("", ("get_order_details", {"order_number": "SS-10482"})),
            reply("Order SS-10482 was delivered."),
            reply("Yes, that's the same order we discussed."),
        ]
    )
    await coord.handle_turn(sess, "Tell me about SS-10482", modality="chat")
    turn_coordinator.configure(coord)
    try:
        spoken = [c async for c in run_turn(str(sess.id), "Is that the one?", modality="voice")]
    finally:
        turn_coordinator.configure(None)
    assert "".join(spoken).strip() == "Yes, that's the same order we discussed."
    history = [m.text for m in planner.requests[-1]["messages"]]
    assert "Tell me about SS-10482" in history and "Order SS-10482 was delivered." in history
    assert "voice conversation" in planner.requests[-1]["system"]


async def test_chat_endpoint_end_to_end(schema_dsn, agent, make_session):
    """HTTP through the real app in the test's event loop (the coordinator owns the test pool)."""
    import httpx

    from app.main import create_app

    sess, token = await make_session("alex-gold")
    coord, *_ = agent([reply("Hi Alex! How can I help?")])
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, database_url=schema_dsn, app_secret="test-secret"
    )
    app.state.coordinator = coord
    auth = {"authorization": f"Bearer {token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.post("/api/v1/chat", json={"message": "hello"}, headers=auth)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["text"] == "Hi Alex! How can I help?"
        assert [e["seq"] for e in body["events"]] == list(range(1, len(body["events"]) + 1))
        bad = await c.post(
            "/api/v1/chat", json={"message": "x", "simulate_failures": ["nuke"]}, headers=auth
        )
        assert bad.status_code == 422
        assert (await c.post("/api/v1/chat", json={"message": "hi"})).status_code == 401
    from app.db.pool import close_pool

    await close_pool(app.state)


async def test_chat_without_model_config_is_503(schema_dsn, make_session, make_client):
    _, token = await make_session("alex-gold")
    with make_client(database_url=schema_dsn, embedding_provider="hashing") as c:
        r = c.post(
            "/api/v1/chat", json={"message": "hi"}, headers={"authorization": f"Bearer {token}"}
        )
        assert r.status_code == 503 and r.json()["error"]["code"] == "llm_not_configured"


async def test_injected_primary_model_outage_falls_back_for_that_turn_only(agent, make_session):
    sess, _ = await make_session("alex-gold")
    coord, planner, _ = agent([reply("Primary here.")], fallback=[reply("Backup here.")])
    r = await coord.handle_turn(sess, "hi", faults=frozenset({"llm_primary_unavailable"}))
    assert r.text == "Backup here." and planner.requests == []
    kinds = [e["type"] for e in r.events]
    assert "retry.scheduled" in kinds and "fallback" in kinds
    # The next turn without the switch uses the primary model again.
    assert (await coord.handle_turn(sess, "hi again")).text == "Primary here."
