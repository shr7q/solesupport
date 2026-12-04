"""Short-lived LiveKit room tokens.

Requires an authenticated session (bearer token). The room name is derived server-side from the
session id; the worker resolves the session from that room name (phase 5 loads it from the DB).
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from livekit import api as lk_api
from pydantic import BaseModel

from app.api.deps import current_session, limiter
from app.config import Settings, get_settings
from app.core.errors import AppError
from app.services.session_service import SessionRecord

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])

ROOM_PREFIX = "support-"


def room_name_for(session_id: str) -> str:
    return f"{ROOM_PREFIX}{session_id}"


def session_id_from_room(room_name: str) -> str | None:
    if not room_name.startswith(ROOM_PREFIX):
        return None
    candidate = room_name[len(ROOM_PREFIX) :]
    try:
        return str(uuid.UUID(candidate))
    except ValueError:
        return None


class VoiceTokenResponse(BaseModel):
    session_id: str
    room: str
    token: str
    livekit_url: str
    expires_in: int


@router.post("/token", response_model=VoiceTokenResponse)
async def create_voice_token(
    request: Request,
    session: SessionRecord = Depends(current_session),
    settings: Settings = Depends(get_settings),
) -> VoiceTokenResponse:
    if not settings.voice_enabled:
        raise AppError("voice_disabled", "Voice is turned off for this deployment.", status=503)
    if not settings.livekit_configured:
        raise AppError(
            "voice_not_configured",
            "Voice is not configured on the server.",
            status=503,
            retryable=False,
        )

    limiter(request, "voice_tokens", settings.rate_limit_voice_tokens_per_hour, 3600).check(
        str(session.id), "voice connections"
    )
    session_id = str(session.id)
    room = room_name_for(session_id)
    ttl = settings.voice_token_ttl_seconds
    token = (
        lk_api.AccessToken(
            settings.livekit_api_key.get_secret_value(),  # type: ignore[union-attr]
            settings.livekit_api_secret.get_secret_value(),  # type: ignore[union-attr]
        )
        .with_identity(f"customer-{session_id}")
        .with_name("Customer")
        .with_ttl(timedelta(seconds=ttl))
        .with_grants(
            lk_api.VideoGrants(
                room_join=True,
                room=room,
                can_publish=True,
                can_subscribe=True,
                can_publish_data=False,
                can_publish_sources=["microphone"],
            )
        )
        .with_room_config(
            lk_api.RoomConfiguration(
                agents=[lk_api.RoomAgentDispatch(agent_name=settings.livekit_agent_name)],
                max_participants=2,
                empty_timeout=60,
            )
        )
        .to_jwt()
    )
    return VoiceTokenResponse(
        session_id=session_id,
        room=room,
        token=token,
        livekit_url=settings.livekit_url or "",
        expires_in=ttl,
    )
