# Implementation status

Last updated: 2026-12-03. Only results actually observed are recorded here.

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

## Open questions
- Exact submission deadline and timezone (spec says confirm from the assessment email).
- Hosting accounts (Railway, Vercel, Supabase, LiveKit Cloud) need the developer's authorization.

## Later phases
2 data and retrieval, 3 agent/auth/transactions, 4 streaming chat and inspector, 5 real voice integration, 6 reliability/evals/deploy, 7 polish. See spec section 19.
