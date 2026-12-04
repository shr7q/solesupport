"""Retrieval evaluation over evaluations/rag_cases.jsonl.

  uv run python -m app.rag.evaluate [--modes dense lexical hybrid] [--split dev|heldout|all]

Relevance is document-level: a case's `expected_sources` are the relevant documents.
Metrics per mode and split: hit@5 (any relevant doc among the 5 delivered chunks), recall@5
(share of relevant docs among them), MRR (first relevant rank among candidates) and access leaks
(a forbidden document anywhere in the candidate list; must be 0). Answer-level facts are checked
in phase 3, once the agent produces answers. Writes evaluations/results/<timestamp>.json and .md.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path

import asyncpg
from pydantic import BaseModel, ConfigDict

from app.config import REPO_ROOT, get_settings
from app.rag.embed import EmbeddingClient, HashingEmbeddingClient, make_embedding_client
from app.rag.retrieve import Mode, RetrievalScope, retrieve
from app.services.policy_config import Tier

CASES = REPO_ROOT / "evaluations" / "rag_cases.jsonl"
RESULTS = REPO_ROOT / "evaluations" / "results"
K = 5


class CaseContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    effective_tier: Tier | None
    verified: bool


class RagCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    split: str
    question: str
    context: CaseContext
    expected_sources: list[str]
    forbidden_sources: list[str]
    required_facts: list[str]
    forbidden_facts: list[str]
    expected_behavior: str


def load_cases(path: Path = CASES) -> tuple[list[RagCase], str]:
    raw = path.read_bytes()
    cases = [RagCase.model_validate_json(line) for line in raw.decode().splitlines() if line]
    if len({c.id for c in cases}) != len(cases):
        raise ValueError("duplicate case ids")
    return cases, hashlib.sha256(raw).hexdigest()[:16]


def score_case(
    case: RagCase, delivered_docs: list[str], ranked_docs: list[str], candidate_docs: set[str]
) -> dict:
    top = delivered_docs  # documents of the K chunks actually handed to the agent
    relevant = set(case.expected_sources)
    first = next((i for i, d in enumerate(ranked_docs, start=1) if d in relevant), None)
    return {
        "id": case.id,
        "split": case.split,
        "hit": bool(relevant & set(top)),
        "recall": len(relevant & set(top)) / len(relevant),
        "rr": 1 / first if first else 0.0,
        "leaks": sorted(set(case.forbidden_sources) & candidate_docs),
        "top_docs": top,
    }


def summarize(rows: list[dict]) -> dict:
    if not rows:
        return {}
    return {
        "n": len(rows),
        "hit_at_5": round(statistics.fmean(r["hit"] for r in rows), 3),
        "recall_at_5": round(statistics.fmean(r["recall"] for r in rows), 3),
        "mrr": round(statistics.fmean(r["rr"] for r in rows), 3),
        "access_leaks": sum(len(r["leaks"]) for r in rows),
        "misses": [r["id"] for r in rows if not r["hit"]],
    }


async def run(
    conn: asyncpg.Connection,
    cases: list[RagCase],
    embedder: EmbeddingClient,
    modes: list[Mode],
    as_of,
) -> dict:
    out: dict = {}
    for mode in modes:
        rows = []
        for c in cases:
            tier = c.context.effective_tier if c.context.verified else None
            r = await retrieve(
                conn, c.question, RetrievalScope(tier, as_of), embedder, mode=mode, top_k=K
            )
            ranked: list[str] = []
            for e in r.candidates:
                if e.document_id not in ranked:
                    ranked.append(e.document_id)
            rows.append(
                score_case(c, r.document_ids, ranked, {e.document_id for e in r.candidates})
            )
        out[mode] = {
            "all": summarize(rows),
            "dev": summarize([r for r in rows if r["split"] == "dev"]),
            "heldout": summarize([r for r in rows if r["split"] == "heldout"]),
            "cases": rows,
        }
    return out


def render_markdown(report: dict) -> str:
    lines = [
        f"# Retrieval evaluation {report['run_at']}",
        "",
        f"- Dataset: `evaluations/rag_cases.jsonl` sha256:{report['dataset_hash']} "
        f"({report['case_count']} cases, document-level relevance, k={K})",
        f"- Embedding model: `{report['embedding_model']}`",
        f"- Index: {report['index']['document_count']} documents, "
        f"{report['index']['chunk_count']} chunks",
    ]
    if report["embedding_model"].startswith("hashing"):
        lines.append(
            "- **Note:** dense scores use the keyless hashing stand-in (word overlap), not a "
            "semantic embedding model. Do not read them as dense-retrieval quality."
        )
    lines += ["", "| Mode | Split | n | hit@5 | recall@5 | MRR | access leaks | misses |"]
    lines.append("|---|---|---|---|---|---|---|---|")
    for mode, res in report["results"].items():
        for split in ("dev", "heldout", "all"):
            s = res[split]
            if s:
                lines.append(
                    f"| {mode} | {split} | {s['n']} | {s['hit_at_5']} | {s['recall_at_5']} | "
                    f"{s['mrr']} | {s['access_leaks']} | {', '.join(s['misses']) or '-'} |"
                )
    return "\n".join(lines) + "\n"


async def _main(args: argparse.Namespace) -> dict:
    settings = get_settings()
    if settings.database_url is None:
        raise RuntimeError("DATABASE_URL is not set")
    embedder = (
        HashingEmbeddingClient() if settings.embedding_provider == "hashing"
        else make_embedding_client(settings)
    )  # fmt: skip
    cases, digest = load_cases()
    if args.split != "all":
        cases = [c for c in cases if c.split == args.split]
    conn = await asyncpg.connect(settings.database_url.get_secret_value())
    try:
        index = await conn.fetchrow(
            "select embedding_model, document_count, chunk_count from policy_index_manifest"
        )
        if index is None or index["embedding_model"] != embedder.model:
            raise RuntimeError("policy index missing or built with another model; run ingest")
        as_of = datetime.now(settings_tz()).date()
        results = await run(conn, cases, embedder, args.modes, as_of)
    finally:
        await conn.close()
    return {
        "run_at": datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ"),
        "dataset_hash": digest,
        "case_count": len(cases),
        "embedding_model": embedder.model,
        "index": dict(index),
        "results": results,
    }


def settings_tz():
    from app.services.policy_config import get_policy_rules

    return get_policy_rules().tz


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.rag.evaluate")
    parser.add_argument("--modes", nargs="+", default=["dense", "lexical", "hybrid"])
    parser.add_argument("--split", choices=["dev", "heldout", "all"], default="all")
    args = parser.parse_args()
    try:
        report = asyncio.run(_main(args))
    except Exception as exc:
        sys.exit(f"evaluation failed: {type(exc).__name__}: {exc}")
    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = RESULTS / f"retrieval-{report['run_at']}"
    stem.with_suffix(".json").write_text(json.dumps(report, indent=2))
    md = render_markdown(report)
    stem.with_suffix(".md").write_text(md)
    print(md)
    print(f"wrote {stem}.json and .md")


if __name__ == "__main__":
    main()
