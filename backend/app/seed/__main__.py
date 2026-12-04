"""Seed CLI.

uv run python -m app.seed validate   # validate fixtures + check manifest is up to date
uv run python -m app.seed manifest   # rewrite data/seed/MANIFEST.md
uv run python -m app.seed load       # replace retail rows with fixtures (= demo reset)
"""

from __future__ import annotations

import argparse
import asyncio
import sys

import asyncpg

from app.config import get_settings
from app.seed.fixtures import DemoClock, load_fixture_file, load_fixtures
from app.seed.manifest import render_manifest
from app.services.policy_config import load_policy_rules


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.seed")
    parser.add_argument("command", choices=["validate", "manifest", "load"])
    args = parser.parse_args()

    settings = get_settings()
    rules = load_policy_rules(settings.policy_rules_path)
    fx = load_fixture_file(settings.seed_path)
    manifest_path = settings.seed_path.parent / "MANIFEST.md"
    rendered = render_manifest(fx)

    if args.command == "validate":
        current = manifest_path.read_text(encoding="utf-8") if manifest_path.exists() else ""
        if current != rendered:
            sys.exit("MANIFEST.md is stale: run `python -m app.seed manifest`")
        orders = sum(len(c.orders) for c in fx.customers)
        print(f"ok: {len(fx.customers)} customers, {len(fx.products)} products, {orders} orders")
    elif args.command == "manifest":
        manifest_path.write_text(rendered, encoding="utf-8")
        print(f"wrote {manifest_path}")
    else:
        if settings.database_url is None:
            sys.exit("DATABASE_URL is not set")
        clock = DemoClock.for_rules(rules, settings.demo_base_date)
        counts = asyncio.run(_load(settings.database_url.get_secret_value(), fx, clock, rules))
        print(
            f"seeded (base date {clock.base_date}): "
            + ", ".join(f"{k}={v}" for k, v in counts.items())
        )


async def _load(dsn, fx, clock, rules):
    conn = await asyncpg.connect(dsn)
    try:
        return await load_fixtures(
            conn, fx, clock=clock, rules=rules,
            app_secret=get_settings().app_secret.get_secret_value(),
        )  # fmt: skip
    finally:
        await conn.close()


if __name__ == "__main__":
    main()
