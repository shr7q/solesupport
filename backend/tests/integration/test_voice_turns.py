"""Phase 5: voice turns through the shared coordinator (no audio; the adapter and persistence)."""

import asyncio
import json

import pytest

from app.core import turn_coordinator
from app.core.turn_coordinator import VOICE_LINES, run_turn
from app.llm.scripted import reply

ATTESTED = {"unworn_outdoors": True, "undamaged": True, "original_packaging": True}


@pytest.fixture
def voice(agent):
    """Install a scripted coordinator for run_turn, as the worker does at startup."""
    made = []

    def make(planner, **kw):
        coord, planner_model, judge = agent(planner, **kw)
        turn_coordinator.configure(coord)
        made.append(coord)
        return coord, planner_model

    yield make
    turn_coordinator.configure(None)


async def speak(session_id, text, sink=None, cancel=None):
    return "".join(
        [
            c
            async for c in run_turn(
                str(session_id), text, modality="voice", sink=sink, cancel=cancel
            )
        ]
    )


async def test_voice_turn_uses_agent_and_forwards_events(voice, make_session, pool):
    sess, _ = await make_session("alex-gold")
    voice([reply("", ("get_membership", {})), reply("You're on the Gold plan.")])
    events = []

    async def sink(env):
        events.append(env)

    spoken = await speak(sess.id, "What plan am I on?", sink)
    assert spoken == "You're on the Gold plan."
    types = [e.type for e in events]
    assert types[0] == "turn.started" and types[-1] == "turn.completed"
    assert events[0].payload["user_text"] == "What plan am I on?"
    assert events[0].payload["modality"] == "voice"
    assert "tool.completed" in types and "response.completed" in types
    async with pool.acquire() as c:
        rows = await c.fetch(
            "select role, modality from messages where session_id=$1 order by id", sess.id
        )
    assert [(r["role"], r["modality"]) for r in rows] == [("user", "voice"), ("assistant", "voice")]


async def test_chat_context_carries_into_voice_and_back(voice, make_session):
    sess, _ = await make_session("alex-gold")
    coord, planner = voice(
        [
            reply("", ("get_order_details", {"order_number": "SS-10482"})),
            reply("Order SS-10482 was delivered."),
            reply("That's the Velocity Runner 2 order we just discussed."),
            reply("Yes, still the same order."),
        ]
    )
    await coord.handle_turn(sess, "Tell me about SS-10482", modality="chat")
    assert "same order" not in await speak(sess.id, "Which shoes were in it?")
    history = [m.text for m in planner.requests[-1]["messages"]]
    assert "Tell me about SS-10482" in history
    r = await coord.handle_turn(sess, "And in chat again?", modality="chat")
    assert "Which shoes were in it?" in [m.text for m in planner.requests[-1]["messages"]]
    assert r.text == "Yes, still the same order."


async def test_expired_or_unknown_session_gets_spoken_notice(voice, make_session, pool):
    sess, _ = await make_session("alex-gold")
    voice([])
    async with pool.acquire() as c:
        # The coordinator's clock is fixed at 2026-12-02 12:00 New York.
        await c.execute("update sessions set expires_at = '2026-12-01T00:00:00Z'")
    assert await speak(sess.id, "hello") == VOICE_LINES["expired"]
    assert await speak("00000000-0000-0000-0000-000000000000", "hello") == VOICE_LINES["expired"]
    assert await speak("not-a-uuid", "hello") == VOICE_LINES["expired"]


async def test_concurrent_chat_turn_makes_voice_wait(voice, make_session):
    sess, _ = await make_session("alex-gold")
    coord, _ = voice([reply("Done.")])
    lock = coord._locks.setdefault(sess.id, asyncio.Lock())
    async with lock:  # a chat turn is running
        assert await speak(sess.id, "hello") == VOICE_LINES["busy"]


async def test_agent_failure_is_spoken_not_raised(voice, make_session):
    sess, _ = await make_session("alex-gold")
    voice([])  # the scripted model raises "script exhausted" on the first call
    assert await speak(sess.id, "hello") == VOICE_LINES["failed"]


async def test_barge_in_keeps_only_heard_text_and_supersedes_unheard_quote(
    voice, make_session, pool
):
    sess, _ = await make_session("alex-gold")
    coord, planner = voice(
        [
            reply("", ("check_return_eligibility", {"item_id": "ITM-001", **ATTESTED})),
            reply(
                "You're eligible. Expected refund $129.00, last day 2026-12-17. Shall I start it?"
            ),
            reply("Okay. What would you like to do instead?"),
        ]
    )
    events = []

    async def sink(env):
        events.append(env)

    await speak(sess.id, "return ITM-001, unworn, undamaged, original box", sink)
    turn_id = events[0].turn_id
    async with pool.acquire() as c:
        assert await c.fetchval("select status from pending_actions") == "pending"

    # The customer cut in after hearing only the first sentence.
    import uuid

    result = await coord.mark_interrupted(sess.id, uuid.UUID(turn_id), "You're eligible.")
    assert len(result["superseded_actions"]) == 1
    async with pool.acquire() as c:
        msg = await c.fetchrow(
            "select content, status from messages where turn_id=$1 and role='assistant'",
            uuid.UUID(turn_id),
        )
        assert (msg["content"], msg["status"]) == ("You're eligible.", "interrupted")
        assert await c.fetchval("select status from pending_actions") == "superseded"
        traced = await c.fetchval(
            "select sanitized_payload from trace_events"
            " where turn_id=$1 and type='voice.interrupted'",
            uuid.UUID(turn_id),
        )
        assert json.loads(traced)["delivered_text"] == "You're eligible."

    # A later "yes" cannot confirm the unheard quote: it goes to the model as a new request.
    spoken = await speak(sess.id, "yes")
    assert spoken == "Okay. What would you like to do instead?"
    history = [m.text for m in planner.requests[-1]["messages"]]
    assert "You're eligible." in history
    assert not any("$129.00" in t for t in history)  # unheard words never enter context
    async with pool.acquire() as c:
        assert (
            await c.fetchval("select count(*) from return_requests where customer_id='CUS-001'")
            == 0
        )


async def test_committed_return_survives_interruption(voice, make_session, pool):
    sess, _ = await make_session("alex-gold")
    coord, _ = voice(
        [
            reply("", ("check_return_eligibility", {"item_id": "ITM-002", **ATTESTED})),
            reply("Expected refund $129.00, last day 2026-12-17. Shall I start it?"),
        ]
    )
    await speak(sess.id, "return ITM-002, unworn, undamaged, boxed")
    events = []

    async def sink(env):
        events.append(env)

    spoken = await speak(sess.id, "yes", sink)
    assert spoken.startswith("Done.")
    import uuid

    result = await coord.mark_interrupted(sess.id, uuid.UUID(events[0].turn_id), "Done.")
    assert result["superseded_actions"] == []
    async with pool.acquire() as c:
        assert (
            await c.fetchval("select count(*) from return_requests where order_item_id='ITM-002'")
            == 1
        )
        assert await c.fetchval("select status from pending_actions") == "committed"
