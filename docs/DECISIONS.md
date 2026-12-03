# Decisions

Deviations from, or choices left open by, `PROJECT_SPEC.md`. Newest last.

## D1. Monorepo tooling: uv workspace + npm (2026-12-03)
Root `pyproject.toml` is a uv workspace with `backend` and `voice_worker` members, so the worker
imports the backend package (`app`) directly and both share one `uv.lock`. Frontend uses npm
(simplest on Vercel). Python 3.12 is used because `livekit-plugins-silero` and
`livekit-plugins-turn-detector` 1.9.1 require Python < 3.15 and 3.12 has the widest wheel support.

## D2. Pinned versions (verified on PyPI / npm, 2026-12-03)
livekit-agents 1.9.1 (+ deepgram, cartesia, silero plugins 1.9.1), livekit-api 2.0.1,
langgraph 1.2.25, fastapi 0.165.0, asyncpg 0.32.0; next 16.5.0, react 19.3.1,
livekit-client 2.26.2, @livekit/components-react 2.9.26. Exact versions are in `uv.lock` and
`frontend/package-lock.json`.

## D3. Turn detector from `livekit.agents.inference`, not the plugin
`livekit-plugins-turn-detector` is deprecated in 1.9 in favour of
`livekit.agents.inference.TurnDetector`. It uses LiveKit Cloud inference (`v1`) when hosted or in
dev mode and falls back to the local `v1-mini` model otherwise.

## D4. Turn handling uses `turn_handling={...}`
1.9 deprecates `allow_interruptions`, `min_interruption_duration`, `turn_detection` etc. as
`AgentSession` kwargs. We pass
`turn_handling={"turn_detection": ..., "interruption": {"enabled": True, "min_duration": 0.3}}`.
0.3 s (default 0.5) is a guess to make barge-in feel quicker; tune in real trials.

## D5. Marker LLM for the voice agent
`AgentSession.generate_reply` raises "trying to generate reply without an LLM model" when
`llm` is unset, even if `Agent.llm_node` is overridden (found by
`voice_worker/tests/test_agent_llm_node.py`). The worker passes `CoordinatorLLM`, a marker
`llm.LLM` whose `chat()` raises, so every reply goes `llm_node` -> `run_turn`.

## D6. Interruption signal and truncation
The authoritative barge-in signal is `conversation_item_added` with an assistant message whose
`interrupted` flag is set; LiveKit already truncates that message to text synchronised with
playback. `truncate_to_spoken` aligns it to our drafted text (to keep punctuation) and never
returns unheard draft text. We then advance the cancellation epoch and emit `voice.interrupted`.
`speech_to_stop_ms` is measured from the `user_state_changed -> speaking` event to that commit,
which is an upper-bound approximation of speech start -> playback stop, not an audio measurement.

## D7. Phase 1 voice token without sessions
Sessions and verification arrive in phase 3. Until then `POST /api/v1/voice/token` accepts an
optional session UUID (or makes one) and mints a 10-minute token restricted to one room, mic-only
publishing, no data publishing, and explicit dispatch of agent `solesupport-voice`. Phase 3 must
require an authenticated session and the worker must load it from the DB.

## D8. Minimal migration runner
A ~40-line forward-only runner (`python -m app.db.migrate`) instead of Alembic: plain SQL files,
one transaction each, tracked in `schema_migrations`. Revisit if down-migrations are needed.

## D9. Dockerfiles install uv with pip
Copying uv from `ghcr.io/astral-sh/uv` is the usual pattern; pip install keeps builds working on
hosts that can't reach ghcr. Not yet built successfully: the dev sandbox's container network
couldn't reach PyPI. CI builds both images.
