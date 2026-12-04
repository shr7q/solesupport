from datetime import date

import pytest

from app.rag.embed import EmbeddingError, HashingEmbeddingClient
from app.rag.ingest import IngestError, ingest
from app.rag.retrieve import RetrievalScope, retrieve
from app.services.policy_config import Tier

TODAY = date(2026, 12, 2)
EMB = HashingEmbeddingClient()


def scope(tier):
    return RetrievalScope(effective_tier=tier, as_of=TODAY)


async def test_ingest_counts_and_is_idempotent(conn, corpus):
    docs, chunks = corpus
    first = await ingest(conn, docs, chunks, EMB)
    assert len(first.added) == 25 and first.embedded_chunks == first.chunks
    second = await ingest(conn, docs, chunks, EMB)
    assert second.embedded_chunks == 0 and len(second.unchanged) == 25
    total = await conn.fetchval("select count(*) from policy_chunks")
    distinct = await conn.fetchval("select count(distinct id) from policy_chunks")
    assert total == distinct == first.chunks
    manifest = await conn.fetchrow("select * from policy_index_manifest")
    assert manifest["embedding_model"] == EMB.model and manifest["chunk_count"] == total


async def test_changed_document_is_reembedded_and_removed_one_deactivated(indexed, corpus):
    docs, chunks = corpus
    changed = docs[0].model_copy(update={"checksum": "different"})
    kept = [changed, *docs[1:-1]]  # drop the last document from the corpus
    report = await ingest(indexed, kept, chunks, EMB)
    assert report.updated == [changed.meta.id]
    assert report.embedded_chunks == len(chunks[changed.meta.id])
    assert report.deactivated == [docs[-1].meta.id]
    active = await indexed.fetchval(
        "select active from policy_documents where id = $1", docs[-1].meta.id
    )
    assert active is False
    assert not await indexed.fetchval(
        "select count(*) from policy_chunks where document_id = $1", docs[-1].meta.id
    )


async def test_embedding_model_change_requires_reindex(indexed, corpus):
    docs, chunks = corpus
    other = HashingEmbeddingClient()
    other.model = "hashing-v1-other"
    with pytest.raises(IngestError, match="--reindex"):
        await ingest(indexed, docs, chunks, other)
    report = await ingest(indexed, docs, chunks, other, reindex=True)
    assert report.embedded_chunks == report.chunks
    models = await indexed.fetch("select distinct embedding_model from policy_chunks")
    assert [r[0] for r in models] == ["hashing-v1-other"]


async def test_embedding_failure_leaves_index_untouched(indexed, corpus):
    docs, chunks = corpus

    class Failing(HashingEmbeddingClient):
        async def embed(self, texts):
            raise EmbeddingError("provider down")

    before = await indexed.fetchval(
        "select string_agg(checksum, ',' order by id) from policy_documents"
    )
    changed = [d.model_copy(update={"checksum": "x"}) for d in docs]
    with pytest.raises(EmbeddingError):
        await ingest(indexed, changed, chunks, Failing())
    after = await indexed.fetchval(
        "select string_agg(checksum, ',' order by id) from policy_documents"
    )
    assert before == after


async def test_tier_filters_applied_before_ranking(indexed):
    q = "How many days do I have to return my shoes and is return shipping free?"
    public = await retrieve(indexed, q, scope(None), EMB)
    gold = await retrieve(indexed, q, scope(Tier.gold), EMB)
    standard = await retrieve(indexed, q, scope(Tier.standard), EMB)
    elite = await retrieve(indexed, q, scope(Tier.elite), EMB)

    def docs_in(r):
        return {e.document_id for e in r.candidates}

    assert {"RET-002", "RET-003", "MEM-002", "MEM-003"}.isdisjoint(docs_in(public))
    assert all(e.audience == "public" for e in public.candidates)
    assert "RET-002" in docs_in(gold) and {"RET-001", "RET-003"}.isdisjoint(docs_in(gold))
    # Expired/suspended Gold resolves to effective Standard: never sees Gold terms.
    assert "RET-001" in docs_in(standard) and {"RET-002", "RET-003"}.isdisjoint(docs_in(standard))
    assert "RET-003" in docs_in(elite) and "RET-002" not in docs_in(elite)


async def test_outdated_and_inactive_documents_excluded(indexed):
    await indexed.execute(
        "update policy_documents set effective_to = '2026-06-01' where id = 'RET-002'"
    )
    await indexed.execute("update policy_documents set active = false where id = 'MEM-002'")
    r = await retrieve(indexed, "Gold membership return window benefits", scope(Tier.gold), EMB)
    ids = {e.document_id for e in r.candidates}
    assert "RET-002" not in ids and "MEM-002" not in ids
    future = await retrieve(
        indexed, "Gold return window", RetrievalScope(Tier.gold, date(2025, 12, 31)), EMB
    )
    assert future.candidates == []  # nothing is effective before 2026-01-01


async def test_hybrid_returns_rank_details_and_respects_top_k(indexed):
    r = await retrieve(indexed, "express shipping fee", scope(None), EMB, top_k=3)
    assert len(r.evidence) == 3
    # The express policy and the plan comparison table both state express fees.
    assert {e.document_id for e in r.evidence} >= {"SHP-002", "MEM-000"}
    top = r.evidence[0]
    assert "#" in top.evidence_id and top.evidence_id.startswith(top.document_id)
    assert top.rrf_score > 0 and (top.dense_rank or top.lexical_rank)
    scores = [e.rrf_score for e in r.candidates]
    assert scores == sorted(scores, reverse=True)
    lex = await retrieve(indexed, "express shipping fee", scope(None), EMB, mode="lexical")
    assert all(e.dense_rank is None for e in lex.candidates)
    assert "embed_ms" not in lex.timings_ms


async def test_lexical_handles_stopword_only_and_injection_like_queries(indexed):
    r = await retrieve(indexed, "the and of", scope(None), EMB, mode="lexical")
    assert r.candidates == []
    r = await retrieve(indexed, "'); drop table policy_chunks; --", scope(None), EMB)
    assert await indexed.fetchval("select count(*) from policy_chunks") > 0
    assert isinstance(r.candidates, list)


async def test_policy_preview_serves_public_docs_only(schema_dsn, indexed, make_client):
    with make_client(database_url=schema_dsn) as client:
        _check_preview(client)


def _check_preview(client):
    r = client.get("/api/v1/policies/RET-001")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Standard Return Policy"
    assert body["sections"][0]["heading"] == "Overview"
    assert any(s["evidence_id"] == "RET-001#return-window" for s in body["sections"])
    assert "30 calendar days" in r.text
    assert client.get("/api/v1/policies/RET-002").status_code == 404  # member-only
    assert client.get("/api/v1/policies/NOPE-1").status_code == 404


async def test_eval_cases_have_no_access_leaks_in_any_mode(indexed):
    """Every curated case's forbidden (wrong-tier) documents stay out of all candidate lists."""
    from app.rag.evaluate import load_cases, run

    cases, _ = load_cases()
    results = await run(indexed, cases, EMB, ["dense", "lexical", "hybrid"], TODAY)
    for mode, res in results.items():
        assert res["all"]["access_leaks"] == 0, (mode, [c for c in res["cases"] if c["leaks"]])
        assert res["all"]["n"] == len(cases)


async def test_member_policy_preview_requires_matching_verified_tier(
    schema_dsn, indexed, seeded, make_client
):
    from app.services.demo_identity import demo_code

    with make_client(database_url=schema_dsn, app_secret="test-secret") as c:

        def session(key, verify=True):
            body = c.post("/api/v1/sessions", json={"demo_key": key}).json()
            auth = {"authorization": f"Bearer {body['token']}"}
            if verify:
                c.post(
                    "/api/v1/sessions/verify",
                    json={"code": demo_code(key, "test-secret")},
                    headers=auth,
                )
            return auth

        assert c.get("/api/v1/policies/RET-002", headers=session("alex-gold")).status_code == 200
        assert (
            c.get(
                "/api/v1/policies/RET-002", headers=session("alex-gold", verify=False)
            ).status_code
            == 404
        )
        # Expired Gold agreement: effective Standard, so Gold terms stay hidden.
        assert (
            c.get("/api/v1/policies/RET-002", headers=session("morgan-gold-expired")).status_code
            == 404
        )
        assert c.get("/api/v1/policies/RET-003", headers=session("alex-gold")).status_code == 404
