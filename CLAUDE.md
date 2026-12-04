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
- Data: `make migrate`, `make seed` (= `make reset-demo`), `make policies` after editing
  `data/policy_rules.yaml` or templates, `make ingest-local` (keyless) / `make ingest`, `make evals`,
  `make check-data` (CI runs it)
- Run: `make api`, `make worker`, `make web`

## Invariants
- Chat and voice both call `run_turn`; never add model calls in adapters.
- The voice worker's `CoordinatorLLM` is a marker only; replies come from `llm_node` -> `run_turn`.
- Room names are `support-<session uuid>`, derived server-side. Never trust client identity.
- Policy numbers live only in `data/policy_rules.yaml`; never hand-edit `data/knowledge_base`.
- The model never executes actions: confirmation is the deterministic route in
  `app/agent/graph.py` / `POST /api/v1/actions/{id}/confirm`; tools only read or quote.
- Tests use `ScriptedChatModel`; it must never be selectable from env.
- Retrieval access is decided from trusted effective tier in SQL, never from model output.
- Model IDs come from env. No secrets, PII or `.env` in git. Retail operations are synthetic.
- Don't claim a feature works unless it was exercised; record results in IMPLEMENTATION_STATUS.
