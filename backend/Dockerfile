# Build from the repo root:  docker build -f backend/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /srv
COPY pyproject.toml uv.lock ./
COPY backend/ backend/
COPY data/ data/
COPY voice_worker/pyproject.toml voice_worker/pyproject.toml
RUN mkdir -p voice_worker/solesupport_voice && touch voice_worker/solesupport_voice/__init__.py \
 && uv sync --locked --no-dev --package solesupport-backend
WORKDIR /srv/backend
EXPOSE 8000
CMD ["sh", "-c", "/srv/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
