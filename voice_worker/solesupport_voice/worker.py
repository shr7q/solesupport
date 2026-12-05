"""LiveKit Agents voice worker.

Run locally:  uv run python -m solesupport_voice.worker dev
Production:   uv run python -m solesupport_voice.worker start

The agent's LLM node is overridden so every final utterance goes through the shared turn
coordinator (`app.core.turn_coordinator.run_turn`), the same LangGraph agent, tools, database
and grounding gate that chat uses. The worker loads the session named by the room
(`support-<session id>`) and refuses unknown or expired sessions. Coordinator events are
forwarded on the data channel (`support.events`) with the generation id attached, so the
browser's chat transcript and inspector show voice turns too.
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
    CloseEvent,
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
from livekit.agents.types import FlushSentinel
from livekit.plugins import cartesia, deepgram, silero

from app.api.voice import session_id_from_room
from app.config import REPO_ROOT, get_settings
from app.core import turn_coordinator
from app.core.events import VOICE_EVENTS_TOPIC, EventEnvelope, EventSequencer, EventType
from app.core.turn_coordinator import TurnCoordinator, run_turn
from solesupport_voice.interruption import GenerationTracker, truncate_to_spoken

# Tests set SOLESUPPORT_SKIP_DOTENV so a developer's real keys never leak into them.
if not os.getenv("SOLESUPPORT_SKIP_DOTENV"):
    load_dotenv(REPO_ROOT / ".env")
log = logging.getLogger("solesupport.voice")

AGENT_NAME = os.getenv("LIVEKIT_AGENT_NAME", "solesupport-voice")
MAX_VOICE_SESSION_SECONDS = int(os.getenv("MAX_VOICE_SESSION_SECONDS", "600"))
MIN_INTERRUPTION_SECONDS = float(os.getenv("VOICE_MIN_INTERRUPTION_SECONDS", "0.3"))
# Say a short filler line if the verified reply is not ready after this many seconds.
# Say a short holding line almost as soon as the customer stops talking, while the agent
# (tools, hybrid retrieval, model, verification) works in parallel. The short delay skips it
# for replies that are ready at once (e.g. confirming a quote, which needs no model call).
FILLER_AFTER_SECONDS = float(os.getenv("VOICE_FILLER_AFTER_SECONDS", "0.3"))
FILLER_LINES = (
    "Give me a moment while I check that. ",
    "One second, let me look that up. ",
    "Let me check that for you. ",
)
FILLER_LINE = FILLER_LINES[0]


def strip_filler(text: str) -> str:
    """The holding line is spoken only; it is not part of the answer the transcript keeps."""
    for line in (*FILLER_LINES, "One moment while I check that. "):
        if text.startswith(line.strip()):
            return text[len(line.strip()) :].lstrip()
    return text


GREETING = "Hi, this is SoleStreet support. How can I help you today?"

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
        turn_id: str | None = None,
    ) -> EventEnvelope:
        env = self._seq.make(type, payload, generation_id=generation_id, turn_id=turn_id)
        self._publish(env)
        return env

    def forward(self, env: EventEnvelope, generation_id: str) -> None:
        """Relay a coordinator event (its own turn id and seq) tagged with the generation."""
        self._publish(env.model_copy(update={"generation_id": generation_id}))

    def _publish(self, env: EventEnvelope) -> None:
        task = asyncio.create_task(self._send(env))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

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
        self._fillers = 0  # rotates FILLER_LINES so the holding line varies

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
        if not user_text.strip():
            # Opening greeting: fixed text, no model call, nothing persisted.
            gen.drafted_text = GREETING
            gen.finished = True
            self.events.emit(
                "response.completed",
                {"text": GREETING, "speaker": "assistant", "stream_mode": "verified"},
                generation_id=gen.generation_id,
            )
            yield GREETING
            return

        async def sink(env: EventEnvelope) -> None:
            if env.type == "turn.started" and env.turn_id:
                gen.turn_id = env.turn_id
            if self.tracker.is_current(gen.generation_id):
                self.events.forward(env, gen.generation_id)

        queue: asyncio.Queue[str | None] = asyncio.Queue()

        async def produce() -> None:
            try:
                async for chunk in run_turn(
                    self.session_id, user_text, modality="voice", cancel=gen.token, sink=sink
                ):
                    await queue.put(chunk)
            finally:
                await queue.put(None)

        producer = asyncio.create_task(produce())
        try:
            first = True
            while True:
                if first:
                    try:
                        chunk = await asyncio.wait_for(queue.get(), FILLER_AFTER_SECONDS)
                    except TimeoutError:
                        if self.tracker.is_current(gen.generation_id):
                            line = FILLER_LINES[self._fillers % len(FILLER_LINES)]
                            self._fillers += 1
                            gen.drafted_text += line
                            yield line  # spoken only; the verified reply follows
                            # End this speech segment so TTS speaks the filler now instead of
                            # buffering it until the answer's text arrives.
                            yield FlushSentinel()
                        chunk = await queue.get()
                    first = False
                else:
                    chunk = await queue.get()
                if chunk is None:
                    break
                if not self.tracker.is_current(gen.generation_id):
                    return  # stale generation: discard late output
                gen.drafted_text += chunk
                yield chunk
            gen.finished = True
        finally:
            if not gen.finished:
                self.tracker.cancel_active("llm_node_aborted")
            if not producer.done():
                producer.cancel()


async def _persist_interruption(coord, session_id: str, turn_id: str, delivered: str) -> None:
    import uuid as _uuid

    try:
        result = await coord.mark_interrupted(
            _uuid.UUID(session_id), _uuid.UUID(turn_id), delivered
        )
        if result["superseded_actions"]:
            log.info("interrupted quote superseded: %s", result["superseded_actions"])
    except Exception:  # noqa: BLE001
        log.exception("failed to persist interruption")


def prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()
    # Import the agent stack while the process is idle, not when a call arrives: on a small
    # container this import blocked the job's event loop for seconds.
    import app.agent.graph  # noqa: F401
    import app.core.factory  # noqa: F401
    import app.llm.anthropic_model  # noqa: F401  (provider SDKs are imported lazily otherwise)
    import app.llm.openai_model  # noqa: F401


# Spare job processes kept warm. The library default in production is one per detected CPU,
# which on a shared host (Railway reports 20) exhausts a 1 GB memory limit and stalls calls.
IDLE_PROCESSES = int(os.getenv("VOICE_IDLE_PROCESSES", "1"))

server = AgentServer(num_idle_processes=IDLE_PROCESSES)
server.setup_fnc = prewarm


_coordinator: TurnCoordinator | None = None


async def get_coordinator() -> TurnCoordinator | None:
    """One coordinator per worker process (shared DB pool), built from the same env as the API.
    None if the model or database is not configured: the worker then keeps the phase 1 test
    reply and says so, instead of pretending to be the agent."""
    global _coordinator
    if _coordinator is not None:
        return _coordinator
    settings = get_settings()
    if settings.database_url is None:
        log.error("DATABASE_URL is not set; voice turns cannot reach the agent")
        return None
    import asyncpg

    from app.core.errors import AppError
    from app.core.factory import build_coordinator

    pool = await asyncpg.create_pool(
        settings.database_url.get_secret_value(), min_size=1, max_size=5, statement_cache_size=0
    )
    try:
        _coordinator = build_coordinator(settings, pool)
    except AppError as exc:
        log.error("voice agent not configured: %s", exc.message)
        await pool.close()
        return None
    turn_coordinator.configure(_coordinator)
    return _coordinator


async def load_room_session(session_id: str):
    """The session a room belongs to, or None if unknown or expired."""
    import uuid as _uuid

    from app.services.session_service import load_session

    coord = await get_coordinator()
    if coord is None:
        return None
    async with coord.pool.acquire() as conn:
        rec = await load_session(conn, _uuid.UUID(session_id))
    if rec is None or rec.expires_at <= coord.clock():
        return None
    return rec


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    session_id = session_id_from_room(ctx.room.name)
    if session_id is None:
        log.warning("refusing job for unexpected room name")
        return
    coord = await get_coordinator()
    if coord is not None and await load_room_session(session_id) is None:
        log.warning("refusing job: session unknown or expired")
        return

    events = EventPublisher(ctx.room, session_id)
    tracker = GenerationTracker()
    pending_tasks: set[asyncio.Task[None]] = set()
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

    @session.on("close")
    def _on_close(ev: CloseEvent) -> None:
        # The session closes when the customer leaves (or on an error). End the job too, so the
        # agent leaves the room: a stale agent keeps the room open, and LiveKit only dispatches
        # a new agent when the room is created, so the next "Start voice" would never get one.
        log.info("voice session closed (%s); leaving the room", ev.reason)
        ctx.shutdown(reason=f"session closed: {ev.reason}")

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
            delivered = strip_filler(truncate_to_spoken(gen.drafted_text if gen else "", heard))
            tracker.cancel_active("barge_in")
            latency_ms = (
                round((time.monotonic() - user_speech_started_at) * 1000)
                if user_speech_started_at
                else None
            )
            turn_id = gen.turn_id if gen else None
            events.emit(
                "voice.interrupted",
                {
                    "reason": "barge_in",
                    "delivered_text": delivered,
                    # Approximate: user speech start -> interrupted item committed.
                    "speech_to_stop_ms": latency_ms,
                },
                generation_id=gen_id,
                turn_id=turn_id,
            )
            log.info("barge-in: delivered %d chars, ~%s ms", len(delivered), latency_ms)
            if coord is not None and turn_id:
                task = asyncio.create_task(
                    _persist_interruption(coord, session_id, turn_id, delivered)
                )
                pending_tasks.add(task)
                task.add_done_callback(pending_tasks.discard)
        elif coord is None and gen is not None and gen.turn_id is None and heard:
            # Stub mode (agent not configured): no coordinator events exist for this reply.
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
