"""Policy ingestion: validate -> chunk -> embed changed documents -> atomic upsert.

  uv run python -m app.rag.ingest --dry-run   # validate and report chunk stats, no DB/API calls
  uv run python -m app.rag.ingest             # embed changed documents and upsert
  uv run python -m app.rag.ingest --reindex   # re-embed everything (e.g. new embedding model)

Unchanged documents (same checksum, chunker version and embedding model) are skipped. All
embedding calls happen before the write transaction, so a provider failure leaves the existing
index untouched. Documents removed from the corpus are deactivated and their chunks deleted.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import sys
from dataclasses import dataclass, field

import asyncpg

from app.config import REPO_ROOT, get_settings
from app.rag.chunk import CHUNKER_VERSION, Chunk, chunk_document
from app.rag.documents import PolicyDocument, load_corpus
from app.rag.embed import EmbeddingClient, make_embedding_client, vector_literal
from app.services.policy_config import PolicyRules, load_policy_rules


class IngestError(RuntimeError):
    pass


@dataclass
class IngestReport:
    documents: int = 0
    chunks: int = 0
    embedded_chunks: int = 0
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    deactivated: list[str] = field(default_factory=list)
    token_stats: dict[str, float] = field(default_factory=dict)
    embedding_model: str | None = None

    def summary(self) -> str:
        return json.dumps(self.__dict__, indent=2)


def index_checksum(doc: PolicyDocument, model: str) -> str:
    return hashlib.sha256(f"{doc.checksum}|{CHUNKER_VERSION}|{model}".encode()).hexdigest()


def _token_stats(chunks: list[Chunk]) -> dict[str, float]:
    t = [c.token_estimate for c in chunks]
    return {
        "min": min(t),
        "median": statistics.median(t),
        "p90": sorted(t)[int(0.9 * (len(t) - 1))],
        "max": max(t),
        "mean": round(statistics.fmean(t), 1),
    }


def prepare(rules: PolicyRules) -> tuple[list[PolicyDocument], dict[str, list[Chunk]]]:
    settings = get_settings()
    docs = load_corpus(settings.knowledge_base_dir, rules, REPO_ROOT)
    chunks = {d.meta.id: chunk_document(d) for d in docs}
    for doc_id, cs in chunks.items():
        if not cs:
            raise IngestError(f"{doc_id}: produced no chunks")
    return docs, chunks


async def ingest(
    conn: asyncpg.Connection,
    docs: list[PolicyDocument],
    chunks: dict[str, list[Chunk]],
    embedder: EmbeddingClient,
    *,
    reindex: bool = False,
) -> IngestReport:
    report = IngestReport(
        documents=len(docs),
        chunks=sum(len(c) for c in chunks.values()),
        token_stats=_token_stats([c for cs in chunks.values() for c in cs]),
        embedding_model=embedder.model,
    )
    manifest = await conn.fetchrow("select embedding_model from policy_index_manifest")
    if manifest and manifest["embedding_model"] != embedder.model and not reindex:
        raise IngestError(
            f"index was built with {manifest['embedding_model']!r}; current model is "
            f"{embedder.model!r}. Re-run with --reindex to rebuild (models are never mixed)."
        )
    existing = {
        r["id"]: r for r in await conn.fetch("select id, checksum, active from policy_documents")
    }
    to_embed: list[PolicyDocument] = []
    for d in docs:
        row = existing.get(d.meta.id)
        if row is None:
            report.added.append(d.meta.id)
            to_embed.append(d)
        elif reindex or not row["active"] or row["checksum"] != index_checksum(d, embedder.model):
            report.updated.append(d.meta.id)
            to_embed.append(d)
        else:
            report.unchanged.append(d.meta.id)
    corpus_ids = {d.meta.id for d in docs}
    report.deactivated = sorted(
        i for i, r in existing.items() if i not in corpus_ids and r["active"]
    )

    # Embed everything first: a failure here raises before any write.
    pending = [c for d in to_embed for c in chunks[d.meta.id]]
    vectors = await embedder.embed([c.search_text for c in pending]) if pending else []
    if len(vectors) != len(pending):
        raise IngestError("embedding count mismatch")
    report.embedded_chunks = len(pending)
    by_chunk = dict(zip((c.id for c in pending), vectors, strict=True))

    corpus_checksum = hashlib.sha256(
        "|".join(sorted(index_checksum(d, embedder.model) for d in docs)).encode()
    ).hexdigest()
    async with conn.transaction():
        for d in to_embed:
            m = d.meta
            await conn.execute(
                """
                insert into policy_documents (id, title, path, category, audience, allowed_tiers,
                  version, effective_from, effective_to, checksum, active, updated_at)
                values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, true, now())
                on conflict (id) do update set title = excluded.title, path = excluded.path,
                  category = excluded.category, audience = excluded.audience,
                  allowed_tiers = excluded.allowed_tiers, version = excluded.version,
                  effective_from = excluded.effective_from, effective_to = excluded.effective_to,
                  checksum = excluded.checksum, active = true, updated_at = now()
                """,
                m.id, m.title, d.path, m.category, m.audience, [t.value for t in m.allowed_tiers],
                m.version, m.effective_from, m.effective_to, index_checksum(d, embedder.model),
            )  # fmt: skip
            await conn.execute("delete from policy_chunks where document_id = $1", m.id)
            await conn.executemany(
                """
                insert into policy_chunks (id, document_id, section_path, section_anchor,
                  chunk_index, content, search_text, token_estimate, metadata, embedding_model,
                  embedding)
                values ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10, $11::vector)
                """,
                [
                    (c.id, m.id, list(c.section_path), c.anchor, c.index, c.content,
                     c.search_text, c.token_estimate,
                     json.dumps({"evidence_id": c.evidence_id, "category": m.category,
                                "position": pos}),
                     embedder.model, vector_literal(by_chunk[c.id]))
                    for pos, c in enumerate(chunks[m.id])
                ],
            )  # fmt: skip
        if report.deactivated:
            await conn.execute(
                "update policy_documents set active = false, updated_at = now() where id = any($1)",
                report.deactivated,
            )
            await conn.execute(
                "delete from policy_chunks where document_id = any($1)", report.deactivated
            )
        await conn.execute(
            """
            insert into policy_index_manifest (id, embedding_model, embedding_dimensions,
              corpus_checksum, document_count, chunk_count, ingested_at)
            values (true, $1, $2, $3, $4, $5, now())
            on conflict (id) do update set embedding_model = excluded.embedding_model,
              embedding_dimensions = excluded.embedding_dimensions,
              corpus_checksum = excluded.corpus_checksum, document_count = excluded.document_count,
              chunk_count = excluded.chunk_count, ingested_at = now()
            """,
            embedder.model, embedder.dimensions, corpus_checksum, report.documents, report.chunks,
        )  # fmt: skip
        stale_model = await conn.fetchval(
            "select count(*) from policy_chunks where embedding_model <> $1", embedder.model
        )
        if stale_model:
            raise IngestError(f"{stale_model} chunks still use another embedding model")
    return report


async def _run(args: argparse.Namespace) -> IngestReport:
    settings = get_settings()
    rules = load_policy_rules(settings.policy_rules_path)
    docs, chunks = prepare(rules)
    if args.dry_run:
        return IngestReport(
            documents=len(docs),
            chunks=sum(len(c) for c in chunks.values()),
            token_stats=_token_stats([c for cs in chunks.values() for c in cs]),
        )
    if settings.database_url is None:
        raise IngestError("DATABASE_URL is not set")
    embedder = make_embedding_client(settings)
    conn = await asyncpg.connect(settings.database_url.get_secret_value())
    try:
        return await ingest(conn, docs, chunks, embedder, reindex=args.reindex)
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.rag.ingest")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--reindex", action="store_true")
    args = parser.parse_args()
    try:
        report = asyncio.run(_run(args))
    except Exception as exc:  # surface a clear message, never silently drop failures
        sys.exit(f"ingestion failed: {type(exc).__name__}: {exc}")
    print(report.summary())


if __name__ == "__main__":
    main()
