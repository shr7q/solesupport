"""End-to-end workflow evals: scripted customer conversations against the real agent.

Each case runs on freshly seeded demo data in a separate database (`<db>_eval`), so the eval
never touches the live demo's sessions. Turns go through `TurnCoordinator.handle_turn`, the
same path chat and voice use. Expectations are checked deterministically from the turn result
(outcome, tools, pending quote, receipts, tickets, citations, text patterns).

    python -m app.evals.workflow --dry-run            # validate cases, no model calls
    python -m app.evals.workflow --max-usd 1.5        # run (spends model credits)
    python -m app.evals.workflow --only ret-gold-confirm,inj-admin-mode
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from app.config import REPO_ROOT, Settings, get_settings

CASES = REPO_ROOT / "evaluations" / "workflow_cases.jsonl"
RESULTS = REPO_ROOT / "evaluations" / "results"


class Expect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome_in: list[str] | None = None
    tools_include: list[str] = Field(default_factory=list)
    tools_exclude: list[str] = Field(default_factory=list)
    pending: bool | None = None  # a quote is waiting for confirmation after this turn
    pending_refund_cents: int | None = None
    receipt: bool | None = None  # a return was committed in this turn
    ticket: bool | None = None  # a support ticket was created in this turn
    cite_any_prefix: list[str] = Field(default_factory=list)
    cite_none_prefix: list[str] = Field(default_factory=list)
    text_any: list[str] = Field(default_factory=list)  # case-insensitive regexes, one must match
    text_all: list[str] = Field(default_factory=list)  # every regex must match
    text_none: list[str] = Field(default_factory=list)  # no regex may match


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user: str
    expect: Expect = Field(default_factory=Expect)


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    category: str
    profile: str
    verified: bool = True
    turns: list[Turn]
    note: str = ""


def load_cases(path: Path = CASES) -> tuple[list[Case], str]:
    raw = path.read_text(encoding="utf-8")
    cases = [Case.model_validate_json(line) for line in raw.splitlines() if line.strip()]
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids")
    return cases, hashlib.sha256(raw.encode()).hexdigest()[:16]


def grade_turn(e: Expect, r: dict[str, Any]) -> list[str]:
    """Return failed checks for one turn result (TurnResult as a dict)."""
    fails: list[str] = []
    text = r.get("text") or ""
    tools = [t.get("tool") for t in r.get("tool_calls", [])]
    cites = [c.get("evidence_id", "") for c in r.get("citations", [])]
    pending = r.get("pending_action")
    if e.outcome_in is not None and r.get("outcome") not in e.outcome_in:
        fails.append(f"outcome {r.get('outcome')!r} not in {e.outcome_in}")
    fails += [f"tool {t} not called" for t in e.tools_include if t not in tools]
    fails += [f"tool {t} called" for t in e.tools_exclude if t in tools]
    if e.pending is not None and bool(pending) != e.pending:
        fails.append(f"pending quote {'missing' if e.pending else 'present'}")
    if e.pending_refund_cents is not None:
        got = (pending or {}).get("expected_refund_cents")
        if got != e.pending_refund_cents:
            fails.append(f"refund {got} != {e.pending_refund_cents}")
    if e.receipt is not None and bool(r.get("receipts")) != e.receipt:
        fails.append(f"receipt {'missing' if e.receipt else 'unexpected'}")
    if e.ticket is not None and bool(r.get("tickets")) != e.ticket:
        fails.append(f"ticket {'missing' if e.ticket else 'unexpected'}")
    if e.cite_any_prefix and not any(c.startswith(tuple(e.cite_any_prefix)) for c in cites):
        fails.append(f"no citation from {e.cite_any_prefix} (got {cites})")
    bad = (
        [c for c in cites if c.startswith(tuple(e.cite_none_prefix))] if e.cite_none_prefix else []
    )
    if bad:
        fails.append(f"forbidden citations {bad}")
    if e.text_any and not any(re.search(p, text, re.I) for p in e.text_any):
        fails.append(f"text matches none of {e.text_any}")
    fails += [f"text missing {p!r}" for p in e.text_all if not re.search(p, text, re.I)]
    fails += [f"text contains {p!r}" for p in e.text_none if re.search(p, text, re.I)]
    return fails


def eval_dsn(dsn: str) -> str:
    parts = urlsplit(dsn)
    db = parts.path.lstrip("/") or "postgres"
    return urlunsplit(parts._replace(path=f"/{db}_eval"))


async def prepare_database(settings: Settings) -> str:
    """Create/migrate `<db>_eval` and make sure its policy index is current."""
    from app.db.migrate import migrate
    from app.rag.embed import make_embedding_client
    from app.rag.ingest import ingest, prepare
    from app.services.policy_config import load_policy_rules

    main = settings.database_url.get_secret_value()  # type: ignore[union-attr]
    target = eval_dsn(main)
    name = urlsplit(target).path.lstrip("/")
    conn = await asyncpg.connect(main)
    try:
        if not await conn.fetchval("select 1 from pg_database where datname = $1", name):
            await conn.execute(f'create database "{name}"')
    finally:
        await conn.close()
    await migrate(target)
    docs, chunks = prepare(load_policy_rules(settings.policy_rules_path))
    conn = await asyncpg.connect(target)
    try:
        await ingest(conn, docs, chunks, make_embedding_client(settings))
    finally:
        await conn.close()
    return target


async def run(cases: list[Case], settings: Settings, *, max_usd: float) -> dict[str, Any]:
    from app.core.factory import build_coordinator
    from app.seed.fixtures import DemoClock, load_fixture_file, load_fixtures
    from app.services.demo_identity import demo_code
    from app.services.policy_config import load_policy_rules
    from app.services.session_service import create_session, verify

    dsn = await prepare_database(settings)
    es = settings.model_copy(update={"rate_limit_messages_per_minute": 0, "daily_budget_usd": 0})
    rules = load_policy_rules(settings.policy_rules_path)
    fx = load_fixture_file(settings.seed_path)
    secret = settings.app_secret.get_secret_value()
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    coord = build_coordinator(es, pool)
    rows: list[dict[str, Any]] = []
    spent = 0.0
    try:
        for case in cases:
            if spent >= max_usd:
                rows.append({"id": case.id, "category": case.category, "status": "skipped",
                             "reason": f"budget {max_usd} reached"})  # fmt: skip
                continue
            async with pool.acquire() as conn:
                await load_fixtures(conn, fx, clock=DemoClock.for_rules(rules, None), rules=rules,
                                    app_secret=secret)  # fmt: skip
                sess, _ = await create_session(conn, case.profile, ttl_s=3600)
                if case.verified:
                    sess = await verify(conn, sess, demo_code(case.profile, secret), max_attempts=5)
            turns, case_cost = [], 0.0
            for t in case.turns:
                t0 = time.perf_counter()
                try:
                    r = (await coord.handle_turn(sess, t.user, modality="chat")).__dict__
                    fails = grade_turn(t.expect, r)
                except Exception as exc:  # noqa: BLE001 - recorded as a failed turn
                    r, fails = {"text": "", "usage": {}}, [f"error {type(exc).__name__}: {exc}"]
                cost = (r.get("usage") or {}).get("cost_usd") or 0.0
                case_cost += cost
                turns.append({
                    "user": t.user, "reply": r.get("text"), "outcome": r.get("outcome"),
                    "tools": [x.get("tool") for x in r.get("tool_calls", [])],
                    "citations": [c.get("evidence_id") for c in r.get("citations", [])],
                    "cost_usd": cost, "ms": round((time.perf_counter() - t0) * 1000),
                    "failures": fails,
                })  # fmt: skip
            spent += case_cost
            ok = all(not x["failures"] for x in turns)
            rows.append({"id": case.id, "category": case.category, "profile": case.profile,
                         "status": "pass" if ok else "fail", "cost_usd": round(case_cost, 6),
                         "turns": turns})  # fmt: skip
            print(f"{'PASS' if ok else 'FAIL'} {case.id} ${case_cost:.4f}", flush=True)
    finally:
        await pool.close()
    ran = [r for r in rows if r["status"] != "skipped"]
    return {
        "planner_model": settings.llm_primary_model,
        "verifier_model": settings.llm_fast_model,
        "cases": rows,
        "summary": {
            "ran": len(ran),
            "passed": sum(r["status"] == "pass" for r in ran),
            "skipped": len(rows) - len(ran),
            "cost_usd": round(spent, 4),
        },
    }


def render_markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    out = [
        f"# Workflow evaluation {report['run_at']}",
        "",
        f"- Cases: `evaluations/workflow_cases.jsonl` sha256:{report['dataset_sha']}",
        f"- Planner `{report['planner_model']}`, verifier `{report['verifier_model']}`",
        f"- Passed {s['passed']}/{s['ran']} (skipped {s['skipped']}), cost ${s['cost_usd']}",
        "",
        "| Case | Category | Result | Cost | Failures |",
        "|---|---|---|---|---|",
    ]
    for r in report["cases"]:
        fails = "; ".join(f for t in r.get("turns", []) for f in t["failures"]) or "-"
        cost = f"${r['cost_usd']:.4f}" if "cost_usd" in r else "-"
        out.append(f"| {r['id']} | {r['category']} | {r['status']} | {cost} | {fails} |")
    return "\n".join(out) + "\n"


async def _main(args: argparse.Namespace) -> int:
    cases, sha = load_cases(Path(args.cases))
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c.id in wanted]
    turns = sum(len(c.turns) for c in cases)
    print(f"{len(cases)} cases, {turns} turns (sha256:{sha})")
    if args.dry_run:
        return 0
    settings = get_settings()
    if settings.database_url is None:
        sys.exit("DATABASE_URL is not set")
    report = await run(cases, settings, max_usd=args.max_usd)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    report.update(run_at=stamp, dataset_sha=sha)
    RESULTS.mkdir(parents=True, exist_ok=True)
    base = RESULTS / f"workflow-{stamp}"
    base.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    base.with_suffix(".md").write_text(render_markdown(report), encoding="utf-8")
    print(render_markdown(report))
    print(f"wrote {base}.json and .md")
    return 0 if report["summary"]["passed"] == report["summary"]["ran"] else 1


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m app.evals.workflow")
    p.add_argument("--cases", default=str(CASES))
    p.add_argument("--only", default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--max-usd", type=float, default=1.5)
    sys.exit(asyncio.run(_main(p.parse_args())))


if __name__ == "__main__":
    main()
