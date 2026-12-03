.PHONY: install db migrate api worker web test lint

install:
	uv sync --all-packages
	cd frontend && npm ci

db:
	docker compose up -d --wait

migrate:
	cd backend && uv run python -m app.db.migrate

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
