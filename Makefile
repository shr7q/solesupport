.PHONY: install db migrate seed reset-demo policies ingest ingest-local evals api worker web test lint check-data

install:
	uv sync --all-packages
	cd frontend && npm ci

db:
	docker compose up -d --wait

migrate:
	cd backend && uv run python -m app.db.migrate

# Demo data. `seed` and `reset-demo` are the same operation: replace all retail rows with fixtures.
seed reset-demo:
	cd backend && uv run python -m app.seed load

# Re-render data/knowledge_base from data/policy_templates + data/policy_rules.yaml.
policies:
	cd backend && uv run python -m app.rag.policies render
	cd backend && uv run python -m app.seed manifest

# Real embeddings (needs OPENAI_API_KEY).
ingest:
	cd backend && uv run python -m app.rag.ingest

# Keyless local index using the hashing stand-in (word overlap, not semantic).
ingest-local:
	cd backend && EMBEDDING_PROVIDER=hashing uv run python -m app.rag.ingest

evals:
	cd backend && uv run python -m app.rag.evaluate

# End-to-end agent conversations on a separate <db>_eval database. Spends model credits.
evals-workflow:
	cd backend && uv run python -m app.evals.workflow --max-usd 1.5

check-data:
	cd backend && uv run python -m app.rag.policies check
	cd backend && uv run python -m app.seed validate
	cd backend && uv run python -m app.rag.ingest --dry-run > /dev/null

api:
	uv run --package solesupport-backend uvicorn app.main:app --app-dir backend --reload --port 8000

worker:
	uv run python -m solesupport_voice.worker dev

web:
	cd frontend && npm run dev

test:
	uv run pytest -q
	cd frontend && npm test

lint:
	uv run ruff check . && uv run ruff format --check .
	cd frontend && npm run lint && npm run typecheck
