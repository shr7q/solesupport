"""Embedding clients.

`OpenAIEmbeddingClient` is the real one (model and dimensions pinned from env).
`HashingEmbeddingClient` is a deterministic, keyless stand-in for tests and offline development:
signed feature hashing of word unigrams and bigrams. It captures word overlap only, so it is NOT a
semantic embedding and its results must never be reported as dense-retrieval quality. It is
refused in production (see Settings.missing_for_readiness and make_embedding_client).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
from typing import Protocol

from app.config import Settings

log = logging.getLogger("solesupport.embed")
DB_VECTOR_DIMENSIONS = 1536  # policy_chunks.embedding column


class EmbeddingError(RuntimeError):
    pass


class EmbeddingClient(Protocol):
    model: str
    dimensions: int

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


_WORD = re.compile(r"[a-z0-9]+")


class HashingEmbeddingClient:
    def __init__(self, dimensions: int = DB_VECTOR_DIMENSIONS):
        self.dimensions = dimensions
        self.model = f"hashing-v1-{dimensions}"

    def _vector(self, text: str) -> list[float]:
        words = _WORD.findall(text.lower())
        feats = words + [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]
        v = [0.0] * self.dimensions
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            v[h % self.dimensions] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]


class OpenAIEmbeddingClient:
    BATCH = 64
    ATTEMPTS = 3

    def __init__(self, api_key: str, model: str, dimensions: int, timeout: float = 30.0):
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key, timeout=timeout, max_retries=0)
        self.model = model
        self.dimensions = dimensions

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.BATCH):
            out.extend(await self._embed_batch(texts[i : i + self.BATCH]))
        return out

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        import openai

        transient = (
            openai.RateLimitError,
            openai.APITimeoutError,
            openai.APIConnectionError,
            openai.InternalServerError,
        )
        for attempt in range(1, self.ATTEMPTS + 1):
            try:
                resp = await self._client.embeddings.create(
                    model=self.model, input=batch, dimensions=self.dimensions
                )
            except transient as exc:
                if attempt == self.ATTEMPTS:
                    raise EmbeddingError(
                        f"embedding failed after retries: {type(exc).__name__}"
                    ) from exc
                delay = 0.5 * 2 ** (attempt - 1)
                log.warning(
                    "embedding transient error %s; retry in %.1fs", type(exc).__name__, delay
                )
                await asyncio.sleep(delay)
                continue
            except openai.OpenAIError as exc:
                raise EmbeddingError(f"embedding failed: {type(exc).__name__}") from exc
            vectors = [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]
            if len(vectors) != len(batch) or any(len(v) != self.dimensions for v in vectors):
                raise EmbeddingError("embedding response has unexpected shape")
            return vectors
        raise AssertionError("unreachable")


def make_embedding_client(settings: Settings) -> EmbeddingClient:
    if settings.embedding_dimensions != DB_VECTOR_DIMENSIONS:
        raise EmbeddingError(
            f"EMBEDDING_DIMENSIONS must be {DB_VECTOR_DIMENSIONS} to match the vector column"
        )
    if settings.embedding_provider == "hashing":
        if settings.is_production:
            raise EmbeddingError("hashing embeddings are for tests only")
        return HashingEmbeddingClient(settings.embedding_dimensions)
    if settings.openai_api_key is None:
        raise EmbeddingError("OPENAI_API_KEY is required for EMBEDDING_PROVIDER=openai")
    return OpenAIEmbeddingClient(
        settings.openai_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_dimensions,
    )


def vector_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"
