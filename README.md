# SoleSupport AI

Real-time chat and voice customer support agent for SoleStreet, a fictional footwear retailer.
AI Engineer take-home. **Work in progress:** phase 1 (foundation and voice proof) of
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

All retail data is synthetic. No real payments, shipping or customer records.
