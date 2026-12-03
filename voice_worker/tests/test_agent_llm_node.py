"""Drives the real LiveKit AgentSession in text mode (no room, STT or TTS) to check that the
overridden LLM node routes through the shared turn coordinator."""

from livekit.agents import AgentSession

from app.core.turn_coordinator import STUB_REPLY
from solesupport_voice.interruption import GenerationTracker
from solesupport_voice.worker import CoordinatorLLM, SupportVoiceAgent


class _Events:
    def __init__(self):
        self.emitted = []

    def emit(self, type, payload=None, *, generation_id=None):
        self.emitted.append((type, payload, generation_id))


async def test_llm_node_streams_coordinator_reply():
    tracker, events = GenerationTracker(), _Events()
    async with AgentSession(llm=CoordinatorLLM()) as session:
        await session.start(SupportVoiceAgent("sid", tracker, events))
        result = await session.run(user_input="Where is my order?")
        result.expect.next_event().is_message(role="assistant")
        msg = result.events[-1].item
        assert msg.text_content.strip() == STUB_REPLY
    assert events.emitted[0][0] == "turn.started"
    assert tracker.active is not None and tracker.active.finished
