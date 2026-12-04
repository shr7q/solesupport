# Build from the repo root:  docker build -f voice_worker/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /srv
COPY pyproject.toml uv.lock ./
COPY backend/ backend/
COPY data/ data/
COPY voice_worker/ voice_worker/
RUN uv sync --locked --no-dev --package solesupport-voice-worker
# Bake VAD / turn-detector weights into the image so cold starts don't download them.
RUN /srv/.venv/bin/python -m solesupport_voice.worker download-files
CMD ["/srv/.venv/bin/python", "-m", "solesupport_voice.worker", "start"]
