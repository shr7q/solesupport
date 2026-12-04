"""Drives the real LiveKit AgentSession in text mode (no room, STT or TTS) to check that the
overridden LLM node routes through the shared turn coordinator adapter."""

import asyncio

from livekit.agents import AgentSession

from app.core.events import EventSequencer
from app.core.turn_coordinator import STUB_REPLY
from solesupport_voice import worker
from solesupport_voice.interruption import GenerationTracker
from solesupport_voice.worker import CoordinatorLLM, SupportVoiceAgent


class _Events:
    def __init__(self):
        self.emitted = []
        self.forwarded = []

    def emit(self, type, payload=None, *, generation_id=None, turn_id=None):
        self.emitted.append((type, payload, generation_id))

    def forward(self, env, generation_id):
        self.forwarded.append((env.type, env.turn_id, generation_id))


async def _run(text, tracker, events):
    async with AgentSession(llm=CoordinatorLLM()) as session:
        await session.start(SupportVoiceAgent("sid", tracker, events))
        result = await session.run(user_input=text)
        result.expect.next_event().is_message(role="assistant")
        return result.events[-1].item.text_content.strip()


async def test_llm_node_without_coordinator_uses_labelled_stub():
    tracker, events = GenerationTracker(), _Events()
    assert await _run("Where is my order?", tracker, events) == STUB_REPLY
    assert tracker.active is not None and tracker.active.finished


async def test_llm_node_forwards_coordinator_events_with_generation(monkeypatch):
    seq = EventSequencer("sid")

    async def fake_run_turn(session_id, text, *, modality, cancel, sink):
        assert (session_id, text, modality) == ("sid", "What plan am I on?", "voice")
        await sink(seq.make("turn.started", {"user_text": text}, turn_id="t-1"))
        await sink(seq.make("tool.started", {"tool": "get_membership"}, turn_id="t-1"))
        await sink(seq.make("response.completed", {"text": "You're Gold."}, turn_id="t-1"))
        yield "You're Gold."

    monkeypatch.setattr(worker, "run_turn", fake_run_turn)
    tracker, events = GenerationTracker(), _Events()
    assert await _run("What plan am I on?", tracker, events) == "You're Gold."
    gen = tracker.active
    assert gen.turn_id == "t-1"
    assert events.forwarded == [
        ("turn.started", "t-1", gen.generation_id),
        ("tool.started", "t-1", gen.generation_id),
        ("response.completed", "t-1", gen.generation_id),
    ]


async def test_slow_turn_speaks_filler_first(monkeypatch):
    monkeypatch.setattr(worker, "FILLER_AFTER_SECONDS", 0.05)

    async def slow_run_turn(session_id, text, *, modality, cancel, sink):
        await asyncio.sleep(0.2)
        yield "Your order is on its way."

    monkeypatch.setattr(worker, "run_turn", slow_run_turn)
    tracker, events = GenerationTracker(), _Events()
    spoken = await _run("where is my order", tracker, events)
    assert spoken.startswith(worker.FILLER_LINES[0].strip())
    assert spoken.endswith("Your order is on its way.")


async def test_filler_is_flushed_before_the_answer_and_rotates(monkeypatch):
    """The filler must end its own speech segment (FlushSentinel) so TTS speaks it while the
    agent is still working, instead of buffering it until the answer arrives."""
    from livekit.agents import ChatContext
    from livekit.agents.types import FlushSentinel

    monkeypatch.setattr(worker, "FILLER_AFTER_SECONDS", 0.01)
    gate = asyncio.Event()

    async def slow_run_turn(session_id, text, *, modality, cancel, sink):
        await gate.wait()
        yield "Answer."

    monkeypatch.setattr(worker, "run_turn", slow_run_turn)
    agent = SupportVoiceAgent("sid", GenerationTracker(), _Events())
    for expected in worker.FILLER_LINES[:2]:
        gate.clear()
        ctx = ChatContext.empty()
        ctx.add_message(role="user", content="where is my order")
        node = agent.llm_node(ctx, [], None)
        assert await node.__anext__() == expected
        assert isinstance(await node.__anext__(), FlushSentinel)  # before the answer exists
        gate.set()
        assert [c async for c in node] == ["Answer."]


async def test_fast_reply_gets_no_filler(monkeypatch):
    async def fast_run_turn(session_id, text, *, modality, cancel, sink):
        yield "Done."

    monkeypatch.setattr(worker, "run_turn", fast_run_turn)
    assert await _run("yes", GenerationTracker(), _Events()) == "Done."


async def test_cancelled_generation_drops_late_output(monkeypatch):
    from livekit.agents import ChatContext

    tracker, events = GenerationTracker(), _Events()
    heard_first = asyncio.Event()

    async def interrupted_run_turn(session_id, text, *, modality, cancel, sink):
        yield "First sentence. "
        await heard_first.wait()
        yield "Stale sentence that must not be spoken."

    monkeypatch.setattr(worker, "run_turn", interrupted_run_turn)
    ctx = ChatContext.empty()
    ctx.add_message(role="user", content="hello")
    node = SupportVoiceAgent("sid", tracker, events).llm_node(ctx, [], None)
    spoken = [await node.__anext__()]
    tracker.cancel_active("barge_in")  # customer starts talking after the first sentence
    heard_first.set()
    spoken += [c async for c in node]
    assert spoken == ["First sentence. "]
    assert tracker.active.cancelled and not tracker.active.finished


def test_strip_filler_keeps_only_the_answer():
    assert (
        worker.strip_filler(worker.FILLER_LINES[1] + "Your order shipped.") == "Your order shipped."
    )
    assert worker.strip_filler("One moment while I check that. As an Elite member") == (
        "As an Elite member"
    )
    assert worker.strip_filler("Give me") == "Give me"  # cut off inside the filler: unchanged
    assert worker.strip_filler("No filler here.") == "No filler here."
