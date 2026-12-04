"""Policy source preview for citations.

Public documents are served to anyone. A member-only document is served only when the request
carries a verified session whose effective tier is in the document's allowed tiers; otherwise it
gets the same 404 as an unknown id.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import asyncpg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.api.deps import bearer
from app.config import Settings, get_settings
from app.core.errors import AppError
from app.db.pool import db_pool
from app.services.action_service import resolve_tier
from app.services.session_service import authenticate

router = APIRouter(prefix="/api/v1/policies", tags=["policies"])
_DOC_ID = re.compile(r"^[A-Z]{3}-\d{3}$")


class PolicySection(BaseModel):
    evidence_id: str
    heading: str
    text: str


class PolicyPreview(BaseModel):
    id: str
    title: str
    version: str
    category: str
    effective_from: str
    sections: list[PolicySection]


@router.get("/{doc_id}", response_model=PolicyPreview)
async def get_policy(
    doc_id: str,
    request: Request,
    token: str | None = Depends(bearer),
    pool: asyncpg.Pool = Depends(db_pool),
    settings: Settings = Depends(get_settings),
) -> PolicyPreview:
    if not _DOC_ID.match(doc_id):
        raise AppError("not_found", "Policy not found.", status=404)
    async with pool.acquire() as conn:
        tier = None
        if token:
            session = await authenticate(conn, token, ttl_s=settings.session_ttl_seconds)
            if session.verified_customer_id:
                _, res = await resolve_tier(conn, session.verified_customer_id, datetime.now(UTC))
                tier = res.effective_tier.value if res.effective_tier else None
        doc = await conn.fetchrow(
            "select id, title, version, category, effective_from from policy_documents"
            " where id = $1 and active and (audience = 'public' or $2::text = any(allowed_tiers))",
            doc_id,
            tier,
        )
        if doc is None:
            raise AppError("not_found", "Policy not found.", status=404)
        rows = await conn.fetch(
            "select metadata->>'evidence_id' as evidence_id,"
            " array_to_string(section_path, ' > ') as heading, content"
            " from policy_chunks where document_id = $1 order by (metadata->>'position')::int",
            doc_id,
        )
    return PolicyPreview(
        id=doc["id"],
        title=doc["title"],
        version=doc["version"],
        category=doc["category"],
        effective_from=doc["effective_from"].isoformat(),
        sections=[
            PolicySection(evidence_id=r["evidence_id"], heading=r["heading"], text=r["content"])
            for r in rows
        ],
    )
