"""Runs only when TEST_DATABASE_URL points at a disposable Postgres with pgvector."""

import os

import asyncpg
import pytest

from app.db.migrate import migrate

DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")


async def test_migrations_install_pgvector_and_are_idempotent():
    await migrate(DSN)
    assert await migrate(DSN) == []
    conn = await asyncpg.connect(DSN)
    try:
        assert await conn.fetchval("select extname from pg_extension where extname='vector'")
        dist = await conn.fetchval("select '[1,0,0]'::vector <=> '[0,1,0]'::vector")
        assert dist == pytest.approx(1.0)
    finally:
        await conn.close()


async def test_readyz_ready_with_database(make_client):
    r = make_client(
        database_url=DSN,
        voice_enabled=False,
        embedding_provider="hashing",
        admin_token="t",
        llm_primary_model="m",
        anthropic_api_key="k",
    ).get("/readyz")
    assert r.status_code == 200, r.text
    assert r.json()["checks"]["database"]["pgvector_installed"] is True
