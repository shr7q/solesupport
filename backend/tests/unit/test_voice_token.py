import base64
import json
import uuid

from app.api.voice import room_name_for, session_id_from_room

LK = {
    "livekit_url": "wss://example.livekit.cloud",
    "livekit_api_key": "APIkey123",
    "livekit_api_secret": "s" * 40,
}


def _claims(token: str) -> dict:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


def test_token_is_scoped_to_one_session_room(make_client):
    sid = str(uuid.uuid4())
    r = make_client(**LK).post("/api/v1/voice/token", json={"session_id": sid})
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


def test_token_generates_session_when_absent(make_client):
    r = make_client(**LK).post("/api/v1/voice/token", json={})
    assert r.status_code == 200
    assert session_id_from_room(r.json()["room"]) == r.json()["session_id"]


def test_token_rejects_non_uuid_session(make_client):
    r = make_client(**LK).post("/api/v1/voice/token", json={"session_id": "../other-room"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "invalid_request"


def test_token_unavailable_without_livekit_config(make_client):
    r = make_client().post("/api/v1/voice/token", json={})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "voice_not_configured"


def test_room_name_round_trip_rejects_foreign_rooms():
    sid = str(uuid.uuid4())
    assert session_id_from_room(room_name_for(sid)) == sid
    assert session_id_from_room("support-not-a-uuid") is None
    assert session_id_from_room(f"other-{sid}") is None
