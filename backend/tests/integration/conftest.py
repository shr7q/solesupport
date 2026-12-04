"""Integration fixtures: each test gets a fresh, migrated Postgres schema (dropped afterwards).

asyncpg passes unknown DSN query parameters as server settings, so `?search_path=...` isolates
both direct connections and the API's pool without touching other data in the database.
"""

import os
import uuid
from datetime import date
from urllib.parse import urlencode

import asyncpg
import pytest

from app.config import REPO_ROOT
from app.db.migrate import migrate
from app.rag.chunk import chunk_document
from app.rag.documents import load_corpus
from app.rag.embed import HashingEmbeddingClient
from app.rag.ingest import ingest
from app.seed.fixtures import DemoClock, load_fixture_file, load_fixtures
from app.services.policy_config import load_policy_rules

BASE_DSN = os.getenv("TEST_DATABASE_URL")
RULES = load_policy_rules()
BASE_DATE = date(2026, 12, 2)


@pytest.fixture
async def schema_dsn():
    if not BASE_DSN:
        pytest.skip("TEST_DATABASE_URL not set")
    schema = f"t_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(BASE_DSN)
    await admin.execute(f"create schema {schema}")
    sep = "&" if "?" in BASE_DSN else "?"
    dsn = f"{BASE_DSN}{sep}{urlencode({'search_path': f'{schema},public'})}"
    try:
        await migrate(dsn)
        yield dsn
    finally:
        await admin.execute(f"drop schema {schema} cascade")
        await admin.close()


@pytest.fixture
async def conn(schema_dsn):
    c = await asyncpg.connect(schema_dsn)
    try:
        yield c
    finally:
        await c.close()


@pytest.fixture
async def seeded(conn):
    fx = load_fixture_file(REPO_ROOT / "data" / "seed" / "fixtures.json")
    clock = DemoClock(BASE_DATE, RULES.tz)
    await load_fixtures(conn, fx, clock=clock, rules=RULES, app_secret="test-secret")
    return conn


@pytest.fixture
def corpus():
    docs = load_corpus(REPO_ROOT / "data" / "knowledge_base", RULES, REPO_ROOT)
    return docs, {d.meta.id: chunk_document(d) for d in docs}


@pytest.fixture
async def indexed(conn, corpus):
    docs, chunks = corpus
    await ingest(conn, docs, chunks, HashingEmbeddingClient())
    return conn


@pytest.fixture
async def pool(schema_dsn, seeded):
    p = await asyncpg.create_pool(schema_dsn, min_size=1, max_size=6)
    try:
        yield p
    finally:
        await p.close()


@pytest.fixture
def make_session(pool):
    """Create a session for a demo profile, optionally verified through the real code check."""
    from app.services.demo_identity import demo_code
    from app.services.session_service import create_session, verify

    async def _make(demo_key: str, *, verified: bool = True):
        async with pool.acquire() as c:
            rec, token = await create_session(c, demo_key, ttl_s=7200)
            if verified:
                rec = await verify(c, rec, demo_code(demo_key, "test-secret"), max_attempts=5)
        return rec, token

    return _make


async def _no_sleep(_):
    return None


@pytest.fixture
def agent(pool, indexed):
    """Coordinator with scripted planner / judge / fallback models and the real everything else."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from app.config import Settings
    from app.core.turn_coordinator import TurnCoordinator
    from app.llm.client import LLMClient
    from app.llm.scripted import ScriptedChatModel

    now = datetime(2026, 12, 2, 12, tzinfo=ZoneInfo("America/New_York")).astimezone(UTC)

    def make(planner, judge=(), fallback=None, planner_model="planner", **settings_kw):
        p = ScriptedChatModel(list(planner), provider="anthropic", model=planner_model)
        j = ScriptedChatModel(list(judge), provider="anthropic", model="fast")
        f = ScriptedChatModel(list(fallback), provider="openai") if fallback is not None else None
        llm = LLMClient(p, f, primary_fast=j, fallback_fast=f, sleep=_no_sleep)
        coord = TurnCoordinator(
            pool=pool,
            settings=Settings(_env_file=None, **settings_kw),
            rules=RULES,
            llm=llm,
            embedder=HashingEmbeddingClient(),
            clock=lambda: now,
        )
        return coord, p, j

    return make
