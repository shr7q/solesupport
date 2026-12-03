"""Minimal forward-only SQL migration runner.

Usage: uv run python -m app.db.migrate
Applies backend/migrations/*.sql in filename order, each in its own transaction, recording
applied files in `schema_migrations`. Use a direct or session-pooler connection (not the
Supabase transaction pooler) for migrations.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import asyncpg

from app.config import get_settings

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


async def migrate(dsn: str, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    files = sorted(migrations_dir.glob("*.sql"))  # noqa: ASYNC240 - tiny, before any IO
    sql = {f.name: f.read_text() for f in files}  # noqa: ASYNC240
    conn = await asyncpg.connect(dsn)
    applied_now: list[str] = []
    try:
        await conn.execute(
            "create table if not exists schema_migrations ("
            " filename text primary key, applied_at timestamptz not null default now())"
        )
        done = {r["filename"] for r in await conn.fetch("select filename from schema_migrations")}
        for name, body in sql.items():
            if name in done:
                continue
            async with conn.transaction():
                await conn.execute(body)
                await conn.execute("insert into schema_migrations(filename) values ($1)", name)
            applied_now.append(name)
    finally:
        await conn.close()
    return applied_now


def main() -> None:
    settings = get_settings()
    if settings.database_url is None:
        sys.exit("DATABASE_URL is not set")
    applied = asyncio.run(migrate(settings.database_url.get_secret_value()))
    print(f"applied {len(applied)} migration(s): {', '.join(applied) or 'none'}")


if __name__ == "__main__":
    main()
