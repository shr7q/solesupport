"""Hybrid policy retrieval with server-side access filters.

Access is decided from trusted server state only (`RetrievalScope`), never from model output:
- unverified, or contract status unknown -> public documents only;
- verified with effective tier T -> documents (public or member-only) whose allowed_tiers
  contain T. A Gold member therefore gets RET-002, not the Standard RET-001, and an expired Gold
  member (effective Standard) gets RET-001, not RET-002.
Filters (audience, tier, active, effective dates, embedding model) are applied in SQL before any
ranking. Dense: cosine distance, top 10. Lexical: Postgres FTS with OR-ed query terms and
ts_rank_cd, top 10. Fusion: reciprocal rank fusion RRF(d) = sum 1/(60 + rank_i(d)), ranks from 1.
Scores are returned separately and are not calibrated probabilities.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

import asyncpg

from app.rag.embed import EmbeddingClient, vector_literal
from app.services.policy_config import Tier

Mode = Literal["dense", "lexical", "hybrid"]
RRF_K = 60
CANDIDATES = 10


@dataclass(frozen=True)
class RetrievalScope:
    """Trusted retrieval context. `effective_tier=None` means public documents only."""

    effective_tier: Tier | None
    as_of: date


@dataclass
class Evidence:
    chunk_id: str
    evidence_id: str
    document_id: str
    title: str
    section: str
    version: str
    audience: str
    content: str
    token_estimate: int
    dense_rank: int | None = None
    dense_similarity: float | None = None
    lexical_rank: int | None = None
    lexical_score: float | None = None
    rrf_score: float = 0.0

    def citation(self) -> dict:
        return {
            "evidence_id": self.evidence_id,
            "document_id": self.document_id,
            "title": self.title,
            "section": self.section,
            "version": self.version,
        }


@dataclass
class RetrievalResult:
    query: str
    mode: Mode
    scope_tier: str | None
    evidence: list[Evidence]
    candidates: list[Evidence]
    timings_ms: dict[str, float] = field(default_factory=dict)
    embedding_model: str | None = None

    @property
    def document_ids(self) -> list[str]:
        seen: list[str] = []
        for e in self.evidence:
            if e.document_id not in seen:
                seen.append(e.document_id)
        return seen


_FILTER = """
  d.active
  and d.effective_from <= $2
  and (d.effective_to is null or d.effective_to > $2)
  and c.embedding_model = $3
  and (($4::text is null and d.audience = 'public')
       or ($4::text is not null and $4::text = any(d.allowed_tiers)))
"""

_COLUMNS = """
  c.id, c.metadata->>'evidence_id' as evidence_id, c.document_id, d.title,
  array_to_string(c.section_path, ' > ') as section, d.version, d.audience, c.content,
  c.token_estimate
"""

_DENSE_SQL = f"""
select {_COLUMNS}, 1 - (c.embedding <=> $1::vector) as score
from policy_chunks c join policy_documents d on d.id = c.document_id
where {_FILTER}
order by c.embedding <=> $1::vector, c.id
limit $5
"""

# OR the stemmed terms: questions rarely contain every term of a clause, so AND semantics
# (websearch_to_tsquery/plainto_tsquery) returns almost nothing for natural questions.
_LEXICAL_SQL = f"""
with q as (
  select nullif(replace(plainto_tsquery('english', $1)::text, ' & ', ' | '), '')::tsquery as tsq
)
select {_COLUMNS}, ts_rank_cd(c.search_vector, q.tsq) as score
from policy_chunks c join policy_documents d on d.id = c.document_id, q
where q.tsq is not null and c.search_vector @@ q.tsq and {_FILTER}
order by score desc, c.id
limit $5
"""


def _row_to_evidence(r: asyncpg.Record) -> Evidence:
    return Evidence(
        chunk_id=r["id"],
        evidence_id=r["evidence_id"],
        document_id=r["document_id"],
        title=r["title"],
        section=r["section"],
        version=r["version"],
        audience=r["audience"],
        content=r["content"],
        token_estimate=r["token_estimate"],
    )


def rrf_fuse(*rankings: list[str], k: int = RRF_K) -> dict[str, float]:
    """Reciprocal rank fusion over ranked id lists (rank 1 = first element)."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return scores


async def retrieve(
    conn: asyncpg.Connection,
    query: str,
    scope: RetrievalScope,
    embedder: EmbeddingClient,
    *,
    mode: Mode = "hybrid",
    top_k: int = 5,
    token_budget: int = 1800,
) -> RetrievalResult:
    query = " ".join(query.split())[:1000]
    tier = scope.effective_tier.value if scope.effective_tier else None
    timings: dict[str, float] = {}
    pool: dict[str, Evidence] = {}
    dense_ids: list[str] = []
    lexical_ids: list[str] = []

    if mode in ("dense", "hybrid"):
        t0 = time.perf_counter()
        [qvec] = await embedder.embed([query])
        timings["embed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        t0 = time.perf_counter()
        rows = await conn.fetch(
            _DENSE_SQL, vector_literal(qvec), scope.as_of, embedder.model, tier, CANDIDATES
        )
        timings["dense_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        for rank, r in enumerate(rows, start=1):
            e = pool.setdefault(r["id"], _row_to_evidence(r))
            e.dense_rank, e.dense_similarity = rank, round(float(r["score"]), 4)
            dense_ids.append(r["id"])

    if mode in ("lexical", "hybrid"):
        t0 = time.perf_counter()
        rows = await conn.fetch(_LEXICAL_SQL, query, scope.as_of, embedder.model, tier, CANDIDATES)
        timings["lexical_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        for rank, r in enumerate(rows, start=1):
            e = pool.setdefault(r["id"], _row_to_evidence(r))
            e.lexical_rank, e.lexical_score = rank, round(float(r["score"]), 4)
            lexical_ids.append(r["id"])

    fused = rrf_fuse(dense_ids, lexical_ids)
    for cid, s in fused.items():
        pool[cid].rrf_score = round(s, 6)
    ranked = sorted(pool.values(), key=lambda e: (-e.rrf_score, e.chunk_id))

    selected: list[Evidence] = []
    used = 0
    for e in ranked:
        if len(selected) >= top_k:
            break
        if selected and used + e.token_estimate > token_budget:
            continue
        selected.append(e)
        used += e.token_estimate
    return RetrievalResult(
        query=query,
        mode=mode,
        scope_tier=tier,
        evidence=selected,
        candidates=ranked,
        timings_ms=timings,
        embedding_model=embedder.model,
    )
