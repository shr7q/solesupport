def test_healthz_is_cheap_and_ok(make_client):
    r = make_client().get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert r.headers["x-request-id"]


def test_readyz_reports_missing_config_by_name_only(make_client):
    r = make_client(livekit_api_secret="super-secret-value").get("/readyz")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "not_ready"
    missing = body["checks"]["config"]["missing"]
    assert "DATABASE_URL" in missing
    assert "LIVEKIT_URL" in missing
    assert "LIVEKIT_API_SECRET" not in missing
    assert "super-secret-value" not in r.text


def test_unknown_route_uses_error_envelope(make_client):
    r = make_client().get("/nope")
    assert r.status_code == 404
    err = r.json()["error"]
    assert err["code"] == "not_found"
    assert set(err) == {"code", "message", "request_id", "retryable"}
