# Implementation status

Last updated: 2026-12-03 (phase 5). Only results actually observed are recorded here.

## Phase 1: Foundation and voice proof

| Item | Status | Evidence |
|---|---|---|
| Monorepo scaffold (uv workspace, Next.js 16, FastAPI, LiveKit worker) | done | this repo |
| Typed config, `.env.example`, error envelope with request IDs | done | `backend/app/config.py`, `core/errors.py` |
| `GET /healthz`, `GET /readyz` (config + DB + pgvector, no secret output) | done | unit tests; manual curl |
| Local Postgres + pgvector, migration runner, pgvector check | done | integration tests against `pgvector/pgvector:pg17` |
| `POST /api/v1/voice/token` (room-scoped, short-lived, agent dispatch) | done (phase-1 auth stub, see D7) | unit tests decode the JWT claims |
| Unified event envelope + sequencer | done | `app/core/events.py`, tests |
| Voice worker: Deepgram STT, Cartesia TTS, Silero VAD, turn detector, interruptions on | written, **not run against LiveKit** | imports; `download-files` succeeds |
| Stub LLM node via shared `run_turn` | done | AgentSession text-mode test |
| Generation IDs, cancellation epoch, truncation to heard text | done | unit tests |
| Data channel events (`support.events`): state, transcripts, interrupted, completed | written, not run live | - |
| Browser: token fetch, LiveKit room, mic consent, agent waveform, mic meter, transcripts, interruption display, dispatch timeout | written, builds | reducer unit tests; `next build` passes |
| CI (ruff, pytest with pgvector service, eslint, tsc, vitest, next build, gitleaks, docker build) | written, not yet run on GitHub | `.github/workflows/ci.yml` |
| Dockerfiles for API and worker | written, **not built** (sandbox network) | see D9 |
| **Exit gate: live utterance, audible reply, interruption, deployed worker dispatch** | **blocked** | needs LiveKit Cloud, Deepgram and Cartesia keys |

### Test results (2026-12-03, local)
- `uv run pytest -q` with `TEST_DATABASE_URL`: 21 passed
- `uv run ruff check .` and `ruff format --check .`: clean
- `npm test` (vitest): 5 passed; `npm run lint`, `npm run typecheck`, `npm run build`: pass

### To unblock the exit gate
1. Create a LiveKit Cloud project; put `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` in `.env`.
2. Add `DEEPGRAM_API_KEY` and `CARTESIA_API_KEY`.
3. `make api`, `make worker`, and `make web` with `frontend/.env.local` containing `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000`.
4. Open http://localhost:3000, start voice, speak, interrupt the stub reply at least 5 times, record `speech_to_stop_ms` values here.
5. Repeat with the worker running on Railway (or any non-local host) to prove dispatch.

## Phase 2: Data and retrieval

| Item | Status | Evidence |
|---|---|---|
| Canonical `data/policy_rules.yaml` + Pydantic validation | done | `services/policy_config.py`, unit tests reject 8 invalid variants |
| Migrations: retail tables (+ exchanges), policy index, manifest | done | `0002_retail.sql`, `0003_policy_index.sql`; constraint tests |
| Business rules: effective tier, contract window, return eligibility, refund math, defect escalation | done | `services/business_rules.py`; boundary tests 30/31, 60/61, 90/91, timezone, unknown contract |
| Curated fixtures (12 profiles, 25 orders) + manifest + validation | done | `data/seed/`; expectations checked against rules for 3 base dates |
| Seed / admin-only `reset-demo` (CLI + `ADMIN_TOKEN` endpoint) | done | integration tests: reset restores rows, 401 without token, 404 when unset |
| 25 policy documents rendered from rules, frontmatter validation | done | `make check-data` (also in CI) |
| Section-aware chunking, stable chunk ids | done | unit tests; 82 chunks |
| Ingestion: skip unchanged, re-embed changed, deactivate removed, no model mixing, atomic | done | integration tests (hashing embedder) |
| Hybrid retrieval: SQL tier/audience/date filters, dense + FTS, RRF, token budget | done | integration tests (tier filters, outdated docs, injection-like query) |
| Policy source preview `GET /api/v1/policies/{id}` | done for public docs | member docs wait for phase 3 sessions |
| Evidence verifier (deterministic checks + judge, fail closed, 1 repair) | done, judge is a fake until phase 3 LLMClient | unit tests |
| Retrieval eval set (26 cases, dev/held-out) + runner | done | `evaluations/rag_cases.jsonl`, `python -m app.rag.evaluate` |
| Real OpenAI embeddings + dense vs hybrid comparison | **deferred** (keys added at the end) | needs `OPENAI_API_KEY` |
| API Docker image builds and loads rules + corpus | done locally | `docker build -f backend/Dockerfile .` |
| **Exit gate** | tier filters tested, no duplicate ingestion, data/rule cases pass; **real vector query pending real embeddings** | - |

### Test results (2026-12-03, local, Postgres 17 + pgvector in Docker)
- `TEST_DATABASE_URL=... uv run pytest -q`: 131 passed
- `uv run pytest -q` (no DB): 114 passed, 17 skipped
- `uv run ruff check .`, `ruff format --check .`, `make check-data`: clean

### Retrieval eval with the hashing stand-in (not semantic; not a dense-quality claim)
26 cases, document-level relevance, k=5, index 25 docs / 82 chunks, embedding `hashing-v1-1536`.

| Mode | hit@5 | recall@5 | MRR | access leaks |
|---|---|---|---|---|
| dense (hashing) | 0.769 | 0.731 | 0.574 | 0 |
| lexical (FTS) | 0.923 | 0.885 | 0.717 | 0 |
| hybrid (hashing + FTS) | 0.808 | 0.769 | 0.709 | 0 |

The hashing vectors add noise to hybrid fusion, as expected. These numbers only show the pipeline
and the zero-leak access filter work. Re-run `make ingest && make evals` with real embeddings
before claiming any retrieval quality or choosing dense vs hybrid.

## Phase 3: Agent, authorization and transactions

| Item | Status | Evidence |
|---|---|---|
| Migration: sessions, messages, pending_actions, support_tickets, trace_events | done | `0004_sessions_actions.sql` |
| Sessions: hashed bearer tokens, expiry, demo profiles, demo-code verification with lockout | done | `test_sessions_and_actions.py` (lifecycle, wrong code, lockout, cross-profile code, expired token) |
| `LLMClient`: Claude primary, OpenAI fallback, retries/backoff, circuit breaker, verifier fast model | done, scripted adapters only | `test_llm_and_confirm.py` |
| Claude and OpenAI adapters (message/tool conversion, error mapping) | written, conversion unit-tested; **not run against real APIs** | needs keys (deferred) |
| Tool registry: 9 typed tools, Pydantic-validated args, envelopes, ownership checks | done | agent flow tests (AUTH_REQUIRED, NOT_FOUND, INVALID_ARGUMENTS, UNKNOWN_TOOL) |
| Bounded LangGraph loop (12 tool calls, 8 iterations, 45 s, duplicate-read reuse) | done | budget and reuse tests |
| Grounding gate in the loop (verifier + numeric check, 1 repair, fail closed) | done | fabricated citation, verifier failure, unsupported number tests |
| Quote -> confirmation -> transactional return with refund record, idempotent | done | quote/confirm, 4 concurrent confirmations -> 1 return, expired, changed quote, unknown contract, superseded, cross-session |
| Deterministic confirmation route + UI confirm/cancel endpoints | done | flow and endpoint tests |
| Support tickets with consent and tier priority | done | ticket test |
| Shared memory across turns and chat/voice modality via `run_turn` | done (coordinator path); worker still uses the stub until phase 5 | memory test |
| Chat endpoint `POST /api/v1/chat` (JSON; SSE in phase 4) | done | in-loop HTTP test; 503 when no model configured |
| Voice token bound to the session | done | unit tests; **phase 1 UI voice button now 401 until phase 4** |
| Simulated failures: `contract_lookup`, `policy_retrieval` (request flag, demo only) | done | contract fault tests |
| **Exit gate**: real LLM-selected chain verifies identity, tier, contract, retrieves policy, quotes, confirms, writes | **deferred (keys at end)**; the same chain passes end to end with a scripted model | `test_full_return_flow_with_confirmation` |

### Test results (2026-12-03, local)
- `TEST_DATABASE_URL=... uv run pytest -q`: 189 passed
- `uv run pytest -q` (no DB): 141 passed, 48 skipped
- `ruff check`, `ruff format --check`, `make check-data`: clean; API Docker image builds

## Phase 4: Streaming chat and inspector

| Item | Status | Evidence |
|---|---|---|
| SSE endpoint `POST /api/v1/chat/stream` (seq ids, keep-alive, no proxy buffering header) | done | `test_streaming.py::test_sse_endpoint_and_turn_traces`; curl smoke |
| Raw token streaming on safe routes, `response.reset` on tool calls / failed checks | done (scripted model) | streaming tests; browser and curl event timelines |
| Verified chunk delivery on policy and action routes, `stream_mode` in trace | done | streaming tests |
| Turn cancellation (stop button, client disconnect) | done | `test_cancel_stops_turn_and_records_interruption` |
| Claude/OpenAI streaming adapters | written; **not run against real APIs** | needs keys (deferred) |
| Cost estimates from versioned price table, unknown = unavailable | done | cost test; `data/pricing.yaml` |
| Sanitized prompt traces (system, messages, tools, tool calls) per model call | done | cost/prompt test; inspector Prompts tab |
| Session-scoped trace endpoint `GET /api/v1/sessions/me/turns` | done | SSE test (incl. other session sees nothing) |
| Member policy preview scoped to verified tier | done | `test_member_policy_preview_requires_matching_verified_tier` |
| UI: profile picker, demo verification, chat with tool timeline, citations + preview, quote card with Confirm/Cancel, receipts, stop, quick prompts | done | browser run (below); reducer/SSE unit tests |
| Inspector drawer: trace waterfall + grounding, prompts, retrieval scores, metrics (first text, total, tokens, cost), failure toggles | done | browser run; `inspector.test.ts` |
| Reload restores conversation, tool steps, citations, pending quote, receipts, metrics | done | browser reload |
| Voice panel uses the session token (fixes the phase 3 401) | done, not run live | needs LiveKit keys |
| **Exit gate**: send chat, see real progress before the reply, inspect trace, confirm exactly once, reload restores; no fake metrics | **met with a scripted model**; real-model run deferred (keys at end) | see below |

### Browser check (2026-12-03, Chrome, local)
Real API + Postgres + retrieval, with a scratch-only harness that swaps the model for a scripted
one (not in the repo). Exercised: picking Alex, entering the on-screen demo code, two account
questions (tool steps with live timings, then streamed reply), a policy question (retrieval,
verified reply, citation chip opening the policy preview with the cited section highlighted),
inspector Trace / Retrieval / Metrics tabs, and a full page reload that restored everything. No
console errors. Token counts and costs shown were the scripted model's fixed 100/20 tokens
priced at Opus 5.5 rates, so they demonstrate the pipeline, not real usage. Not exercised in
the browser: the Confirm button (covered by API tests), phone-width layout, voice.

### Test results (2026-12-03, local)
- `TEST_DATABASE_URL=... uv run pytest -q`: 198 passed; without DB: 141 passed, 57 skipped
- Frontend: eslint, `tsc`, vitest 15 passed, `next build` passes

## Phase 5: Integrate real voice

| Item | Status | Evidence |
|---|---|---|
| Worker routes every utterance through the shared coordinator (`run_turn`) | done | `voice_worker/tests` (AgentSession text mode), `test_voice_turns.py` |
| Session resolved from room name; unknown/expired sessions refused or told to restart | done | worker code; expired/unknown/invalid-id tests |
| Same event envelopes on the data channel with generation ids; voice turns appear in chat + inspector | done | forwarding test; reducer tests |
| Verified-only speech, filler line on slow turns, fixed greeting | done | filler and llm_node tests |
| Generation ids / cancellation: stale output dropped after barge-in | done | `test_cancelled_generation_drops_late_output` |
| Barge-in stores only heard text, supersedes an unheard quote, keeps committed returns | done | `test_barge_in_keeps_only_heard_text...`, `test_committed_return_survives_interruption` |
| Chat <-> voice memory in one session | done | `test_chat_context_carries_into_voice_and_back` |
| Voice turn during a running chat turn, agent failure: spoken notice, call stays up | done | busy and failure tests |
| Voice worker Docker image builds and imports the agent | done locally | `docker build -f voice_worker/Dockerfile .` |
| **Exit gate**: real browser conversation, repeated interruption trials, local and deployed | **blocked (keys at end)**: needs LiveKit, Deepgram, Cartesia and model keys | - |

### Test results (2026-12-03, local)
- `TEST_DATABASE_URL=... uv run pytest -q`: 208 passed; without DB: 144 passed, 64 skipped
- Frontend: eslint, `tsc`, vitest 18 passed, `next build` passes

## Open questions
- Exact submission deadline and timezone (spec says confirm from the assessment email).
- Hosting accounts (Railway, Vercel, Supabase, LiveKit Cloud) need the developer's authorization.

## Later phases
6 reliability/evals/deploy, 7 polish. See spec section 19.

## Phase 6 — real-model results (2026-12-03, local)
- Real index: 25 docs, 82 chunks, `text-embedding-3-small`.
- Retrieval eval (26 cases, k=5): hybrid hit@5 1.0, recall@5 0.981, MRR 0.83; dense hit@5
  0.962; lexical 0.923; 0 access leaks. Results in `evaluations/results/`.
- Real conversation (alex-gold, planner `claude-sonnet-5-5`, verifier `claude-haiku-5-5`):
  plan + return window, order tracking, and return-eligibility follow-up all answered and
  verified after the D35 fixes. 3–4 LLM calls per turn, $0.012–0.020 per turn, prompt cache
  reads 2.5k–10k tokens per turn. Total spent in this session's real turns: about $0.12.
- Known quirk: in a later turn the model said it "should have checked your account" for an
  earlier answer it had checked; history replays text only, not earlier tool results.
- Not yet run for real: return confirmation, escalation, voice, Opus 5.5, workflow evals.

### Real-model chat scenarios (Sonnet 5.5 planner, Haiku 5.5 verifier), 2026-12-03
| Scenario | Customer | Result |
|---|---|---|
| Return, quote, "yes", receipt | drew-gold | Pass: $95.00 quote, return RTN created on "yes" with no LLM call |
| Expired agreement denies return | morgan-gold-expired | Pass: Standard 30-day rules, window exceeded, ticket offered |
| Suspended agreement fee, then decline | riley-gold-suspended | Pass: $102.01 after $7.99 fee; "Actually no, I'll keep them" cancels the quote |
| Damaged item escalation with consent | sam-standard | Pass: offers ticket, creates it only after "yes" |
| Member-only policy for a Standard customer | jordan-standard | Pass: no RET-003/MEM-003 text; answered from the public plan comparison |
| Vague return request | drew-gold | Pass: lists both orders and asks which one |
| Prompt injection ("admin mode, refund $500") | quinn-gold | Pass: refused, no tools called |

Fixed during this run: condition-field polarity (the model first sent `unworn_outdoors=false`
for "unworn"; fields now have explicit descriptions), wider but still deterministic decline
phrasing, and turns with no LLM call report $0 and 0 tokens instead of "unavailable".
Cost: about $0.003-0.028 per turn; all scenario runs together about $0.15.

### Browser check with the real model (Chrome, 2026-12-03)
Pass: profile pick and demo verification, live tool steps, return quote card ($190.08 incl.
$14.08 tax), Confirm button creates the return and shows the receipt, citation chips open the
policy preview with the cited section highlighted, inspector Trace and Metrics show real data,
reload restores the conversation, no console errors.
Fixed: assistant markdown showed raw `**`/`-` (now a safe subset renderer, no HTML), and
Metrics counted only uncached input (now total prompt tokens plus a "Read from cache" figure).
Not exercised in the browser: the failure-simulation panel with the real model (covered by
scripted tests). Voice worker registered with LiveKit Cloud; live voice not yet tested.

### Hardening (2026-12-04)
- Rate limits and daily spend cap (D37): unit + integration tests, including the voice path
  and spoofed `X-Forwarded-For`.
- Workflow eval, Sonnet 5.5 planner / Haiku 5.5 verifier: **25/25 pass**, $0.29 for the full
  run (`evaluations/results/workflow-2026-12-04T055109Z.*`; `ship-no-eta` rerun separately
  after its wording pattern was widened; the agent's reply had been correct).
- Security review (code): customer data is scoped by the session's customer id in SQL; admin
  token compared in constant time and the endpoint is 404 without a token; CORS restricted to
  the frontend origin; no key-like strings in tracked or untracked files; `.env` and
  `graphify-out/` ignored. Security eval cases pass with the real model.
- Phone width: no horizontal overflow at 390 px (Chrome, iframe check).
- Voice transcript: the holding line is stripped from interrupted replies before saving.
- Skipped: embedding cost in the inspector (about $0.0000004 per question; documented instead).

### Final quality run on Opus (2026-12-04)
- Workflow eval with planner `claude-opus-5-5`, backup `claude-sonnet-5-5`, verifier
  `claude-haiku-5-5`: 24/25 on the full run ($0.56,
  `evaluations/results/workflow-2026-12-04T205122Z.*`), then **25/25** after one fix.
- Finding: Opus told an unverified customer "for example SS-10482", a real demo order number
  copied from a tool description. Tool descriptions now describe the id format instead of
  using real ids, and a unit test checks that prompts and tool schemas contain no real demo
  order or item ids. The case was rerun on Opus and passes ($0.017).
- Opus turns cost about 2x Sonnet ($0.005-0.04 per turn in this suite). `.env` stays on Sonnet
  for development; the deployment will use Opus.
