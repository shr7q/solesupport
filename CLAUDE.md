# SoleSupport AI

Source of truth: `PROJECT_SPEC.md`. Progress and real test results: `docs/IMPLEMENTATION_STATUS.md`.
Deviations from the spec: `docs/DECISIONS.md`.

## Layout
- `backend/` FastAPI app (`app`), shared turn coordinator (`app/core/turn_coordinator.py`), migrations.
- `voice_worker/` LiveKit Agents worker (`solesupport_voice`), imports `app` from backend.
- `frontend/` Next.js 16 App Router. Read `frontend/AGENTS.md` before editing it.
- uv workspace at the root (`pyproject.toml`, `uv.lock`); npm in `frontend/`.

## Commands
- Install: `uv sync --all-packages` and `cd frontend && npm ci`
- Python checks: `uv run ruff check . && uv run ruff format --check . && uv run pytest -q`
- DB tests: `docker compose up -d --wait` then `TEST_DATABASE_URL=postgresql://solesupport:solesupport@localhost:5432/solesupport uv run pytest -q`
- Frontend checks: `cd frontend && npm run lint && npm run typecheck && npm test && npm run build`
- Run: `make api`, `make worker`, `make web`

## Invariants
- Chat and voice both call `run_turn`; never add model calls in adapters.
- The voice worker's `CoordinatorLLM` is a marker only; replies come from `llm_node` -> `run_turn`.
- Room names are `support-<session uuid>`, derived server-side. Never trust client identity.
- Model IDs come from env. No secrets, PII or `.env` in git. Retail operations are synthetic.
- Don't claim a feature works unless it was exercised; record results in IMPLEMENTATION_STATUS.
