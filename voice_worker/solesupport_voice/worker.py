"""LiveKit Agents voice worker.

Run locally:  uv run python -m solesupport_voice.worker dev
Production:   uv run python -m solesupport_voice.worker start

The agent's LLM node is overridden so every final utterance goes through the shared turn
coordinator (`app.core.turn_coordinator.run_turn`), the same path chat uses. In phase 1 that
coordinator is a stub that streams a fixed multi-sentence reply.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterable
from typing import Any

from dotenv import load_dotenv
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    AgentStateChangedEvent,
    ChatContext,
    ConversationItemAddedEvent,
    FunctionTool,
    JobContext,
    JobProcess,
    ModelSettings,
    UserInputTranscribedEvent,
    UserStateChangedEvent,
    cli,
    inference,
    llm,
)
from livekit.plugins import cartesia, deepgram, silero

from app.api.voice import session_id_from_room
from app.config import REPO_ROOT
from app.core.events import VOICE_EVENTS_TOPIC, EventEnvelope, EventSequencer, EventType
from app.core.turn_coordinator import run_turn
from solesupport_voice.interruption import GenerationTracker, truncate_to_spoken

load_dotenv(REPO_ROOT / ".env")
log = logging.getLogger("solesupport.voice")

AGENT_NAME = os.getenv("LIVEKIT_AGENT_NAME", "solesupport-voice")
MAX_VOICE_SESSION_SECONDS = int(os.getenv("MAX_VOICE_SESSION_SECONDS", "600"))
MIN_INTERRUPTION_SECONDS = float(os.getenv("VOICE_MIN_INTERRUPTION_SECONDS", "0.3"))

# Map LiveKit agent states onto the UI state model in section 11.4.
_STATE_MAP = {
    "initializing": "connecting",
    "idle": "listening",
    "listening": "listening",
    "thinking": "thinking",
    "speaking": "speaking",
}


class EventPublisher:
    """Publishes unified envelopes on the reliable data channel, topic `support.events`."""

    def __init__(self, room: rtc.Room, session_id: str) -> None:
        self._room = room
        self._seq = EventSequencer(session_id)
        self._tasks: set[asyncio.Task[None]] = set()

    def emit(
        self,
        type: EventType,
        payload: dict[str, Any] | None = None,
        *,
        generation_id: str | None = None,
    ) -> EventEnvelope:
        env = self._seq.make(type, payload, generation_id=generation_id)
        task = asyncio.create_task(self._send(env))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return env

    async def _send(self, env: EventEnvelope) -> None:
        try:
            await self._room.local_participant.publish_data(
                env.to_json(), reliable=True, topic=VOICE_EVENTS_TOPIC
            )
        except Exception:  # noqa: BLE001 - a dropped UI event must not kill the call
            log.warning("failed to publish %s", env.type, exc_info=True)


class CoordinatorLLM(llm.LLM):
    """Marker LLM. AgentSession refuses to generate replies without an `llm`, but our agent
    overrides `llm_node` so model calls happen inside the shared turn coordinator instead.
    This must never be called directly."""

    @property
    def model(self) -> str:
        return "turn-coordinator"

    @property
    def provider(self) -> str:
        return "solesupport"

    def chat(self, **kwargs: Any) -> llm.LLMStream:
        raise RuntimeError("CoordinatorLLM.chat called; llm_node should route to run_turn")


class SupportVoiceAgent(Agent):
    def __init__(self, session_id: str, tracker: GenerationTracker, events: EventPublisher):
        super().__init__(
            instructions="SoleStreet support voice agent. Responses come from the coordinator."
        )
        self.session_id = session_id
        self.tracker = tracker
        self.events = events

    async def llm_node(
        self,
        chat_ctx: ChatContext,
        tools: list[FunctionTool],
        model_settings: ModelSettings,
    ) -> AsyncIterable[str]:
        user_text = ""
        for item in reversed(chat_ctx.items):
            if getattr(item, "role", None) == "user":
                user_text = item.text_content or ""
                break

        gen = self.tracker.begin()
        self.events.emit("turn.started", {"modality": "voice"}, generation_id=gen.generation_id)
        try:
            async for chunk in run_turn(
                self.session_id, user_text, modality="voice", cancel=gen.token
            ):
                if not self.tracker.is_current(gen.generation_id):
                    return  # stale generation: discard late output
                gen.drafted_text += chunk
                yield chunk
            gen.finished = True
        finally:
            if not gen.finished:
                self.tracker.cancel_active("llm_node_aborted")


def prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()


server = AgentServer()
server.setup_fnc = prewarm


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    session_id = session_id_from_room(ctx.room.name)
    if session_id is None:
        log.warning("refusing job for unexpected room name")
        return
    # Phase 3: load the session from the database here and refuse unknown/expired sessions.

    events = EventPublisher(ctx.room, session_id)
    tracker = GenerationTracker()
    user_speech_started_at: float | None = None

    session = AgentSession(
        vad=ctx.proc.userdata["vad"],
        llm=CoordinatorLLM(),
        stt=deepgram.STT(
            model=os.getenv("DEEPGRAM_STT_MODEL") or "nova-3",
            interim_results=True,
        ),
        tts=cartesia.TTS(
            model=os.getenv("CARTESIA_TTS_MODEL") or "sonic-3",
            **({"voice": v} if (v := os.getenv("TTS_VOICE_ID")) else {}),
        ),
        turn_handling={
            "turn_detection": inference.TurnDetector(),
            "interruption": {"enabled": True, "min_duration": MIN_INTERRUPTION_SECONDS},
        },
    )

    @session.on("agent_state_changed")
    def _on_state(ev: AgentStateChangedEvent) -> None:
        events.emit("voice.state", {"state": _STATE_MAP.get(ev.new_state, ev.new_state)})

    @session.on("user_state_changed")
    def _on_user_state(ev: UserStateChangedEvent) -> None:
        nonlocal user_speech_started_at
        if ev.new_state == "speaking":
            user_speech_started_at = time.monotonic()

    @session.on("user_input_transcribed")
    def _on_transcript(ev: UserInputTranscribedEvent) -> None:
        events.emit(
            "transcript.final" if ev.is_final else "transcript.partial",
            {
                "utterance_id": ev.item_id,
                "text": ev.transcript,
                "speaker": "user",
                "final": ev.is_final,
            },
        )

    @session.on("conversation_item_added")
    def _on_item(ev: ConversationItemAddedEvent) -> None:
        item = ev.item
        if getattr(item, "role", None) != "assistant":
            return
        gen = tracker.active
        gen_id = gen.generation_id if gen else None
        heard = item.text_content or ""
        if item.interrupted:
            delivered = truncate_to_spoken(gen.drafted_text if gen else "", heard)
            tracker.cancel_active("barge_in")
            latency_ms = (
                round((time.monotonic() - user_speech_started_at) * 1000)
                if user_speech_started_at
                else None
            )
            events.emit(
                "voice.interrupted",
                {
                    "reason": "barge_in",
                    "delivered_text": delivered,
                    # Approximate: user speech start -> interrupted item committed.
                    "speech_to_stop_ms": latency_ms,
                },
                generation_id=gen_id,
            )
            log.info("barge-in: delivered %d chars, ~%s ms", len(delivered), latency_ms)
            # Phase 3: persist assistant message with status=interrupted and `delivered` only.
        else:
            events.emit(
                "response.completed",
                {"text": heard, "speaker": "assistant", "finish_reason": "stop"},
                generation_id=gen_id,
            )

    await session.start(agent=SupportVoiceAgent(session_id, tracker, events), room=ctx.room)
    events.emit("voice.state", {"state": "listening"})
    await session.generate_reply(instructions="greet")

    async def _limit() -> None:
        await asyncio.sleep(MAX_VOICE_SESSION_SECONDS)
        log.info("voice session hit MAX_VOICE_SESSION_SECONDS")
        events.emit("voice.state", {"state": "off", "reason": "max_duration"})
        await session.aclose()
        ctx.shutdown(reason="max_voice_session_seconds")

    limiter = asyncio.create_task(_limit())

    async def _stop_limiter() -> None:
        limiter.cancel()

    ctx.add_shutdown_callback(_stop_limiter)


if __name__ == "__main__":
    cli.run_app(server)
