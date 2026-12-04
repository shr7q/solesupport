# SoleSupport AI

Real-time chat and voice customer support agent for SoleStreet, a fictional footwear retailer.
AI Engineer take-home. **Work in progress:** phases 1-5 (foundation, data and retrieval, agent and transactions, streaming chat and inspector, voice on the shared agent) of
[`PROJECT_SPEC.md`](PROJECT_SPEC.md). See [`docs/IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md)
for what actually works and has been tested.

## Stack
Next.js 16 + TypeScript (frontend) · FastAPI + LangGraph (API) · LiveKit Agents worker with
Deepgram STT, Cartesia TTS, Silero VAD and LiveKit turn detection · Postgres + pgvector.

## Quick start
Requires Python 3.12, [uv](https://docs.astral.sh/uv/), Node 22 and Docker.

```bash
cp .env.example .env              # fill in LiveKit, Deepgram, Cartesia keys for voice
make install
make db && cd backend && uv run python -m app.db.migrate && cd ..
make seed                         # synthetic demo data (same as make reset-demo)
make ingest-local                 # keyless policy index (hashing stand-in); `make ingest` with OPENAI_API_KEY
make api                          # http://localhost:8000/healthz
make worker                       # LiveKit voice worker (dev mode)
echo "NEXT_PUBLIC_API_BASE_URL=http://localhost:8000" > frontend/.env.local
make web                          # http://localhost:3000
```

## Tests
```bash
make lint
make test
# DB integration tests:
TEST_DATABASE_URL=postgresql://solesupport:solesupport@localhost:5432/solesupport uv run pytest -q
```

## Data and retrieval
- `data/policy_rules.yaml` holds every policy number. Business rules read it at runtime and the
  25 Markdown policies in `data/knowledge_base` are rendered from it (`make policies`).
- `data/seed/fixtures.json` defines the demo personas; see `data/seed/MANIFEST.md` for profiles,
  order numbers and expected outcomes. Reviewers share one dataset; reset it with
  `make reset-demo` or `POST /api/v1/admin/reset-demo` (`Authorization: Bearer $ADMIN_TOKEN`).
- Retrieval: tier/audience filters in SQL, pgvector cosine top 10 + Postgres FTS top 10, fused
  with reciprocal rank fusion. Chunks are one per policy section (82 chunks, median ~41 tokens).
- `make evals` runs the 26-case retrieval evaluation (`evaluations/rag_cases.jsonl`).

## Agent
- One LangGraph loop shared by chat and voice (`app/core/turn_coordinator.py`). The model picks
  from 9 typed tools (identity status, subscription tier, contract status, orders, shipment,
  policy retrieval, return eligibility, escalation); identity, tier and ownership come from the
  server session, never from the model.
- Returns: the model can only prepare a quote. A short "yes" or the Confirm button runs a
  locked, idempotent transaction that re-checks every rule.
- Answers that use policy are checked against the retrieved evidence before they are sent.
- Claude is the primary model with OpenAI fallback, retries and a circuit breaker.

## Chat UI and inspector
- Pick a demo customer, verify with the labelled demo code, then chat. Replies stream over SSE;
  tool steps appear live before the answer. Answers that quote policy or amounts are checked
  first and then sent ("verified"); greetings and clarifying questions stream token by token.
- The inspector drawer shows each turn's waterfall, model calls (sanitized prompts, tokens,
  estimated cost), retrieval scores, grounding checks, and toggles to simulate failures.

## Voice
- The LiveKit worker sends every utterance through the same agent as chat, in the same session,
  so an order discussed in chat can be referred to by voice and vice versa.
- Voice speaks only verified final text (a short "one moment" line covers slow turns). If you
  interrupt, only the words you heard are kept, and a return quote you did not hear in full has
  to be re-quoted before a "yes" can confirm it.

All retail data is synthetic. No real payments, shipping or customer records.
