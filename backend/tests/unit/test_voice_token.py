import base64
import json
import uuid
from datetime import UTC, datetime, timedelta

from app.api.deps import current_session
from app.api.voice import room_name_for, session_id_from_room
from app.services.session_service import SessionRecord

LK = {
    "livekit_url": "wss://example.livekit.cloud",
    "livekit_api_key": "APIkey123",
    "livekit_api_secret": "s" * 40,
}


def _session(sid: str) -> SessionRecord:
    now = datetime.now(UTC)
    return SessionRecord(uuid.UUID(sid), "CUS-001", "Alex Rivera", None, None, 0, None, now,
                         now + timedelta(hours=1))  # fmt: skip


def _authed(make_client, sid: str, **settings):
    client = make_client(**settings)
    client.app.dependency_overrides[current_session] = lambda: _session(sid)
    return client


def _claims(token: str) -> dict:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


def test_token_is_scoped_to_one_session_room(make_client):
    sid = str(uuid.uuid4())
    r = _authed(make_client, sid, **LK).post("/api/v1/voice/token")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["room"] == f"support-{sid}"
    claims = _claims(body["token"])
    assert claims["video"]["room"] == body["room"]
    assert claims["video"]["roomJoin"] is True
    assert claims["video"]["canPublishSources"] == ["microphone"]
    assert claims["sub"] == f"customer-{sid}"
    assert claims["exp"] - claims["nbf"] <= 600
    assert claims["roomConfig"]["agents"][0]["agentName"] == "solesupport-voice"


def test_token_requires_a_session(make_client):
    r = make_client(**LK).post("/api/v1/voice/token")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_client_cannot_choose_the_room(make_client):
    sid = str(uuid.uuid4())
    other = str(uuid.uuid4())
    r = _authed(make_client, sid, **LK).post("/api/v1/voice/token", json={"session_id": other})
    assert r.status_code == 200
    assert r.json()["room"] == f"support-{sid}"  # body is ignored; room comes from the session


def test_token_unavailable_without_livekit_config(make_client):
    r = _authed(make_client, str(uuid.uuid4())).post("/api/v1/voice/token")
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "voice_not_configured"


def test_room_name_round_trip_rejects_foreign_rooms():
    sid = str(uuid.uuid4())
    assert session_id_from_room(room_name_for(sid)) == sid
    assert session_id_from_room("support-not-a-uuid") is None
    assert session_id_from_room(f"other-{sid}") is None
