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

## D10. Curated fixture file instead of a random generator (2026-12-03)
`data/seed/fixtures.json` is hand-written: 12 personas, 10 products, 25 orders, boundary cases
(30/31, 60/61, 90/91 days, no ETA, open return, already returned, discounted + taxed line, last
unit, missing agreement). Dates are signed day offsets from `DEMO_BASE_DATE` (default today,
America/New_York), so "delivered 45 days ago" stays true whenever the demo is reset. Each item can
carry a hand-written `expected` outcome; a unit test checks those against the business rules for
three base dates (including DST changes). `data/seed/MANIFEST.md` is generated from the file.

## D11. Demo verification codes are derived, not stored
Code = 6 digits of HMAC-SHA256(APP_SECRET, demo_key); the DB stores only a salted scrypt hash.
No raw code is in git, and rotating APP_SECRET (then reseeding) rotates every code. Phase 3 shows
the code in a labelled demo dialog.

## D12. Retrieval access semantics
`allowed_tiers` on every document means "applies to these effective tiers". Unverified sessions
(and sessions whose contract lookup failed) see all public documents. Verified sessions see
public and member-only documents whose `allowed_tiers` contain their effective tier. So the
Standard return policy (RET-001) is public but hidden from active Gold members, who get RET-002;
an expired Gold member (effective Standard) gets RET-001 and never RET-002. Public plan
comparisons (MEM-000) apply to all tiers. The filter is in SQL, before ranking.

## D13. Lexical query uses OR-ed terms
`websearch_to_tsquery`/`plainto_tsquery` AND every term, which returns almost nothing for natural
questions. We take `plainto_tsquery` (stemming, stop words) and replace `&` with `|`, ranked by
`ts_rank_cd`. Stop-word-only queries return no lexical candidates.

## D14. Chunk sizes are smaller than the spec's 350-550 token start
Policy sections are short and self-contained, so each `##` section is one chunk (25 documents ->
82 chunks; estimated tokens min 7, median 41, p90 58, max 122). Sections over 550 tokens would
be split on paragraphs/words with a ~60-token overlap; none exist today. Tokens are estimated as
chars/4 to avoid a tokenizer download; chunk boundaries do not depend on exact counts here.

## D15. Keyless hashing embedder; real embeddings deferred
`EMBEDDING_PROVIDER=hashing` is a deterministic word-overlap vector (feature hashing, 1536 dims)
used by tests and keyless local runs. It is not semantic, is refused in production, and eval
reports label it. Every chunk stores its embedding model; ingestion refuses to mix models unless
`--reindex`. Per the developer's preference, API keys (OpenAI for embeddings) are added at the
end, so the real dense vs hybrid comparison is pending.

## D16. Schema split by phase
Phase 2 migrations create the retail tables, `exchanges` (stretch, so conflict checks can include
it) and the policy index. `sessions`, `messages`, `pending_actions`, `support_tickets` and
`trace_events` arrive with phase 3. Demo reset = truncate and reload all retail tables in one
transaction (`make reset-demo` or `POST /api/v1/admin/reset-demo` with `ADMIN_TOKEN`); phase 3
must extend it to session-linked rows.

## D17. Grounding verifier interface
`verify_answer` runs deterministic checks first (evidence present, cited ids were retrieved,
every number in the answer appears in cited evidence or typed facts), then a judge callable
(prompt -> JSON) whose output is schema-validated. Judge timeout, error or invalid output fails
closed. The LLM-backed judge is wired in phase 3 via `LLMClient`; until then tests use fakes.

## D18. Corpus is 25 documents
Spec suggests ~20 (with optional ones). Standard membership details are folded into the public
plan overview MEM-000; REF-002 (payment method) into REF-001; SHP-005 (ETA limits) into SHP-003;
the optional PRD-001 size guide is skipped. Templates live in `data/policy_templates`; numbers
come only from `data/policy_rules.yaml` and CI fails if the rendered corpus is stale.

## D19. Integration tests isolate by schema
Each DB test creates a schema, runs migrations into it via `?search_path=<schema>,public` on the
DSN (asyncpg passes it as a server setting) and drops it afterwards, so tests never touch dev
data in the same database.

## D20. Conversation state in Postgres tables, not the LangGraph checkpointer (phase 3)
LangGraph runs one compiled `StateGraph` per turn. Durable state lives in our own tables:
`messages` (user/assistant text, status, citations), `sessions` (verified customer, active
order), `pending_actions` and `trace_events`. Each turn rebuilds the model context from the last
12 messages plus trusted session context in the system prompt. This avoids a second database
driver (the Postgres checkpointer needs psycopg; we use asyncpg) and keeps the database the
single source of truth. Trade-off: no mid-turn resume after a crash; an interrupted turn is
recorded as `interrupted` and the next turn starts clean.

## D21. Confirmation is a deterministic route, not a model tool
The model can prepare a quote (`check_return_eligibility` records a pending action when the item
is eligible and the condition is attested) but has no tool that executes a return. A short,
unambiguous "yes" (`agent/confirm.py`) or the UI Confirm button
(`POST /api/v1/actions/{id}/confirm`) runs `execute_return`, which re-checks ownership, contract,
window and amounts with row locks, supersedes a changed quote, and uses the pending action's
idempotency key as the return's unique key. The trace still shows an `initiate_return` tool
span. The receipt text is rendered from the receipt, not by the model.

## D22. Grounding gate placement
Every final draft goes through `answer`: if policy was retrieved (or ids cited), the full
verifier runs (deterministic checks + fast-model judge, fail closed); otherwise only the
numeric check runs (every number must appear in typed tool facts). One repair round, then a
fixed "couldn't confirm, offer a ticket" reply. `stream_mode` is `verified` on policy and
action routes and `raw` otherwise; phase 4 streams accordingly.

## D23. LLM client and Claude request shape
`LLMClient` owns retries (SDK retries off so each attempt is traced): 2 attempts per provider
with jittered backoff for timeout / rate limit / 5xx / connection, then the fallback provider.
A per-provider circuit breaker (3 failures, 30 s cooldown, one half-open trial) skips a failing
provider. Claude requests follow the current API: no `thinking` parameter (current models think
adaptively and reject `disabled`), optional `output_config.effort`, `tool_choice: auto` with
`strict` tools (forced tool choice is rejected), assistant content (including thinking blocks)
replayed unchanged within a tool loop, and the server-side refusal fallback
(`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`) on by default
(`ANTHROPIC_REFUSAL_FALLBACK`). A final refusal falls through to the OpenAI provider.
Suggested models: `claude-opus-5-5` (planner), `claude-haiku-5-5` (verifier/voice). Not yet
exercised against the real APIs (keys are added at the end).

## D24. Sessions and demo verification
Opaque 256-bit bearer token (sha256 stored), 2 h sliding inactivity expiry capped at 12 h.
Session creation returns the profile's demo code with a "demo only" label; `POST
/api/v1/sessions/verify` checks it (5 attempts per session, then locked). The verified customer
can only be the profile chosen at session creation (DB check constraint). Rate limiting of
session creation and turns is still to do (phase 6). One turn at a time per session (in-process
lock, 409 otherwise); single API replica assumed.

## D25. Voice token now requires a session
`POST /api/v1/voice/token` takes the bearer session; the room is `support-<session id>` and any
client-supplied id is ignored. The phase 1 browser page does not create sessions yet, so its
voice button gets 401 until the phase 4 UI adds profile selection and verification. `run_turn`
keeps the phase 1 stub only while no coordinator is configured (the voice worker), which phase
5 replaces.

## D26. Streaming modes: raw tokens on safe routes, verified chunks elsewhere (phase 4)
Planner calls stream real model text deltas (`response.delta`, `stream_mode: raw`) only while
the turn has retrieved no policy and computed no eligibility. If the model then calls a tool,
or the final numeric check fails, the server emits `response.reset` and the browser drops that
preview; text before a tool call is never treated as the answer. Policy- and action-bearing
replies, and fixed system replies (receipts, fallbacks), are sent only after the grounding gate,
split into sentence segments with `stream_mode: verified` and no artificial delay.
`response.completed` is always the authoritative text. Claude streaming uses the SDK stream
helper; `eager_input_streaming` stays off because tool inputs are tiny and server-side strict
schema validation is worth keeping.

## D27. SSE over POST with fetch, not EventSource
`POST /api/v1/chat/stream` carries the JSON body and bearer token, which EventSource cannot.
Frames are `id: <seq>` / `event: <type>` / `data: <envelope>`, with keep-alive comments every
15 s and `X-Accel-Buffering: no`. A client disconnect cancels the turn at the next safe point;
`POST /api/v1/chat/cancel` does the same explicitly (committed actions are never undone). Events
are persisted when the turn ends, so a dropped stream recovers by reloading
`/api/v1/sessions/me` + `/api/v1/sessions/me/turns`; replay of a turn that is still running
is not supported.

## D28. Cost estimates
`data/pricing.yaml` (version `2026-11-03`) lists Anthropic list prices for Opus 5.5, Sonnet 5.5
and Haiku 5.5 as cached in the Claude API reference. Cost = tokens x price per million; a model
not in the table (for example the OpenAI fallback until it is chosen and priced) gives
"unavailable", and a turn or session total is unavailable if any call is. Embedding usage is
not counted yet.

## D29. Frontend structure
One client component tree (`components/SupportApp.tsx`) with pure, unit-tested modules for the
SSE parser (`lib/sse.ts`), chat reducer (`lib/chat.ts`) and inspector derivations
(`lib/inspector.ts`). The session token lives in `sessionStorage` (this tab only) so reloads
restore the conversation; switching profile starts a new session. The inspector is hidden, not
unmounted, when closed, so tab and turn selection survive. Member-only policy previews are
served only to a verified session whose effective tier allows the document.

## D30. Voice speaks only verified final text (phase 5)
Voice turns run through the same coordinator as chat. Speech cannot be taken back, so raw token
previews (which chat may reset) are never spoken: the worker speaks the checked final reply,
sentence by sentence. To hide the extra latency a fixed filler line ("One moment while I check
that.") is spoken if no reply is ready after `VOICE_FILLER_AFTER_SECONDS` (1.5 s). The filler is
audio-only and never stored as the assistant reply. The opening greeting is fixed text (no model
call, not persisted).

## D31. Barge-in persistence and unheard quotes
Turns finish (and are stored) before playback, so an interruption is applied afterwards:
`TurnCoordinator.mark_interrupted` replaces the stored reply with only the delivered words
(status `interrupted`), records a `voice.interrupted` trace event, and supersedes a return quote
created in that turn if it is still unconfirmed. A later "yes" therefore cannot confirm a quote
the customer did not hear in full; the agent re-quotes. Committed returns are never undone.

## D32. Worker session and coordinator
The worker builds one coordinator per process from the same env as the API
(`app/core/factory.py`) and refuses jobs whose room session is unknown or expired. Each voice
turn reloads the session, so verifying on screen mid-call takes effect on the next utterance.
If the model or database is not configured, the worker keeps the clearly labelled phase 1 test
reply instead of pretending to be the agent. A voice turn while a chat turn is running gets a
spoken "one moment" line (409 on the shared per-session lock). Coordinator events are forwarded
on the data channel with the generation id, and the browser feeds them into both the voice
transcript and the chat transcript and inspector.

## D33. Prompt caching and a cheaper development model (phase 6)
- **Spec:** cost visibility per turn; model IDs from env.
- **Decision:** the system prompt is split at `SYSTEM_CACHE_BOUNDARY` into fixed instructions
  (cached together with the tool definitions, shared across turns and customers) and per-turn
  session context (date, verification, pending quote) after it. Planner calls also use
  top-level automatic caching so each tool-loop call reads the conversation prefix back from
  cache. Verifier calls (no tools) get only the fixed-prefix breakpoint, because their tail is
  unique per call. Cache reads/writes are recorded per call and priced from `data/pricing.yaml`;
  cached tokens without a listed cache price make the cost "unavailable", never a guess.
- **Development model:** while prompts and tools are being fixed, `LLM_PRIMARY_MODEL` is set
  to `claude-sonnet-5-5` (half Opus 5.5's list price). Final evals, the demo and the Loom use
  `claude-opus-5-5`, the spec's model. It is a one-line `.env` change.
- **Tests:** the root `conftest.py` stops tests reading the developer's `.env` (Settings
  `env_file` off; the worker skips `load_dotenv` when `SOLESUPPORT_SKIP_DOTENV` is set).
- **Not yet verified:** cache hits against the real API (`cache_read_tokens > 0` on the second
  planner call of a turn). Checked on the first real-model run.

## D34. Backup chat model is another Claude model (phase 6)
- **Spec:** retries, then a fallback provider.
- **Decision (user request):** OpenAI is no longer the chat fallback; it is used only for
  embeddings. `LLM_FALLBACK_PROVIDER=anthropic` with a smaller Claude model (Haiku 5.5 while
  developing on Sonnet; Sonnet 5.5 once the primary is Opus). Circuit breakers are now kept per
  `provider:model`, so the backup is still tried when the primary model's breaker is open.
- **Trade-off:** this covers model-level failures (overload, timeouts on one model) but not a
  full Anthropic outage; in that case the agent returns the honest "service unavailable" reply.

## D35. Fixes from the first real-model run (phase 6)
- Strict tool schemas reject integer `minimum`/`maximum` and `enum` next to a type list: the
  orders `limit` range is enforced by Pydantic only, nullable enums use `anyOf`. A unit test
  checks every tool schema for these.
- The judge invented ids for account facts ("FACTS", "CTR-001"), which failed every answer.
  Facts are now passed to the judge keyed as `FACTS:<key>` and only those ids (or retrieved
  evidence ids) are accepted. The judge checks only factual claims, not offers or wording.
- The planner is told to answer only what was asked; the repair note lists the unsupported
  claims and tells the model to write directly to the customer (no "corrected version" text).

## D36. Voice holding line is spoken immediately (phase 6, user feedback)
- **Finding (live voice test):** the "one moment" filler was heard only after the answer was
  ready. It waited 1.5 s, and the TTS sentence buffer held it until more text (the answer)
  arrived.
- **Decision:** the filler starts after 0.3 s (`VOICE_FILLER_AFTER_SECONDS`) and is followed by
  LiveKit's `FlushSentinel`, which ends that speech segment so it is synthesised and played
  while the turn (tools, hybrid retrieval, model, verification) keeps running. The short delay
  skips the filler for instant replies such as confirming a quote. Three phrasings rotate.

## D37. Rate limits and a daily spend cap (phase 6)
- Per session: 8 messages per minute (chat and voice share the limit, checked in the turn
  coordinator). Per client IP: 20 new sessions per hour. Per session: 12 voice tokens per hour.
  In-memory sliding windows: one API process and one worker; counters reset on restart. A
  shared store (Redis) would be needed with several replicas.
- Daily cap (`DAILY_BUDGET_USD`, default $2): before each turn the coordinator sums today's
  recorded `turn.completed` cost (UTC day, from the database, so chat, voice and restarts share
  it). At the cap, chat gets a 429 with a plain message and voice speaks it. Turns from models
  without a listed price are not counted (none are configured).
- `X-Forwarded-For` is used only with `TRUST_PROXY_HEADERS=true`, so clients cannot spoof
  their IP to dodge the session limit.
- Demo reset still logs everyone out (it truncates sessions along with retail data). Kept on
  purpose: sessions point at orders, quotes and messages that the reset replaces.

## D38. Workflow evals (phase 6)
- `evaluations/workflow_cases.jsonl` (25 cases, 29 turns): policy, shipping, every return
  scenario in the seed manifest, escalation with consent, and security (unverified access,
  another customer's order, member-only policy, prompt injection, changing the refund amount).
- `python -m app.evals.workflow` runs them through `TurnCoordinator.handle_turn` on a separate
  `<db>_eval` database, reseeded before every case, with a `--max-usd` cost guard. Checks are
  deterministic: outcome, tools, quote amount, receipts, tickets, citations, text patterns.
  A unit test cross-checks every expected refund and eligibility against the seed fixtures.

## D39. Voice worker keeps one warm process and preloads the agent (phase 7)
- LiveKit Agents' production default keeps one idle job process per detected CPU. On Railway
  (20 reported vCPUs, 1 GB memory) this filled memory and the worker restarted mid-call.
- `VOICE_IDLE_PROCESSES` (default 1) sets the warm pool explicitly. The prewarm step imports
  the agent stack and model SDKs so a call never pays that import on its event loop.
- Trade-off: each warm process holds about 120 MB more, in exchange for no multi-second stalls
  during calls. Measured peak during a call: 1023 MB of 1 GB; concurrent calls need more memory.

## D40. Simulated primary-model outage (phase 7)
- The Failures tab gains "Main model (planner) is unavailable" (`llm_primary_unavailable`),
  so the retry and fallback path can be shown live, as the spec's walkthrough plan asks.
- The planner's first model fails every attempt without contacting the provider; the real
  retry (`retry.scheduled`) and `fallback` events and the attempt list are produced by the same
  client code a real outage uses, labelled `simulated_outage`.
- Simulated failures never update the circuit breakers: those are shared by every visitor, so a
  demo must not block the primary model for anyone else. Verifier calls are not affected.

