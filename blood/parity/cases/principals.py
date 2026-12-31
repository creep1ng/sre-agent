ADMIN, DEMO = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"]
NEW = {"principal_id": "parity-agent", "kind": "agent", "display_name": "Paridad ñ 😀"}
K = {"Idempotency-Key": "parity-principal-0001"}


def post(body, headers=K, key=ADMIN, **rest):
    return {"method": "POST", "path": "/v1/principals", "as": key, "body": body, "headers": headers, **rest}


STEPS = [
    {"method": "GET", "path": "/health/live", "status": 200},
    {"method": "GET", "path": "/nope", "status": 404}, {"method": "GET", "path": "/openapi.json", "status": 200},
    {"method": "DELETE", "path": "/v1/whoami", "status": 405},
    {"method": "GET", "path": "/v1/whoami", "as": ADMIN, "status": 200},
    {"method": "GET", "path": "/v1/whoami", "status": 401, "headers": {"X-Request-ID": "0b8f7f0e-3f0b-4a53-9f0b-6a0d5f1f2a11"}},
    {"method": "GET", "path": "/v1/whoami", "as": "sre_" + "x" * 40, "status": 401},
    {"method": "GET", "path": "/v1/whoami", "headers": {"Authorization": "Basic abc"}, "status": 401},
    {"method": "GET", "path": "/v1/whoami", "headers": {"Authorization": "bearer " + ADMIN}, "status": 200},
    post(NEW, status=201, save="made"),
    post(NEW, status=201, name="replay"),
    post(NEW | {"display_name": "other"}, status=409, name="same key, other payload"),
    post(NEW, {"Idempotency-Key": "parity-principal-0002"}, status=409, name="existing id"),
    post(NEW, {}, status=400), post(NEW, {"Idempotency-Key": "short"}, status=400),
    post(NEW | {"extra": 1}, status=422), post(NEW | {"kind": "robot"}, status=422),
    post(NEW | {"display_name": ""}, status=422), post(NEW | {"display_name": 5}, status=422),
    post(NEW | {"principal_id": "NO"}, status=422), post(b"{not json", status=422), post([], status=422),
    post(NEW, key=DEMO, status=403), post(NEW, key="", status=401),
    {"method": "GET", "path": "/v1/principals", "as": ADMIN, "status": 200},
    {"method": "GET", "path": "/v1/principals?limit=2", "as": ADMIN, "status": 200},
    {"method": "GET", "path": "/v1/principals?limit=0", "as": ADMIN, "status": 422},
    {"method": "GET", "path": "/v1/principals?limit=101", "as": ADMIN, "status": 422},
    {"method": "GET", "path": "/v1/principals?limit=+5", "as": ADMIN, "status": 422},
    {"method": "GET", "path": "/v1/principals?cursor=x", "as": ADMIN, "status": 422},
    {"method": "GET", "path": "/v1/principals", "as": DEMO, "status": 403},
    {"method": "GET", "path": "/v1/principals/parity-agent", "as": ADMIN, "status": 200},
    {"method": "GET", "path": "/v1/principals/absent-one", "as": ADMIN, "status": 404},
    {"method": "GET", "path": "/v1/principals/X", "as": ADMIN, "status": 422},
    {"method": "PUT", "path": "/v1/principals/parity-agent/status", "as": ADMIN, "status": 200,
     "body": {"status": "inactive", "expected_updated_at": {"$": "made.updated_at"}}},
    {"method": "PUT", "path": "/v1/principals/parity-agent/status", "as": ADMIN, "status": 409, "name": "stale",
     "body": {"status": "active", "expected_updated_at": {"$": "made.updated_at"}}},
    {"method": "PUT", "path": "/v1/principals/absent-one/status", "as": ADMIN, "status": 404,
     "body": {"status": "active", "expected_updated_at": {"$": "made.updated_at"}}},
    {"method": "PUT", "path": "/v1/principals/parity-agent/status", "as": ADMIN, "status": 422,
     "body": {"status": "active", "expected_updated_at": "2026-01-01T00:00:00"}, "name": "naive instant"},
]
