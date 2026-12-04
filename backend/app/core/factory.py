"""Builds the shared TurnCoordinator from env settings (used by the API and the voice worker)."""

from __future__ import annotations

import asyncpg

from app.config import Settings
from app.core.errors import AppError
from app.core.turn_coordinator import TurnCoordinator
from app.llm.client import make_llm_client
from app.rag.embed import EmbeddingError, make_embedding_client
from app.services.policy_config import load_policy_rules


def build_coordinator(settings: Settings, pool: asyncpg.Pool) -> TurnCoordinator:
    llm = make_llm_client(settings)
    if not llm.configured:
        raise AppError(
            "llm_not_configured", "The assistant model is not configured on the server.", status=503
        )
    try:
        embedder = make_embedding_client(settings)
    except EmbeddingError as exc:
        raise AppError(
            "retrieval_not_configured", "Policy search is not configured.", status=503
        ) from exc
    return TurnCoordinator(
        pool=pool,
        settings=settings,
        rules=load_policy_rules(settings.policy_rules_path),
        llm=llm,
        embedder=embedder,
    )
