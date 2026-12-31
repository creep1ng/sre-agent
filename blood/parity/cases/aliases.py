ADMIN, DEMO = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"]
AT = "/v1/model-aliases"
NEW = {"model_alias_id": "parity-model", "alias": "parity-alias", "concrete_model": "vendor/Model-1.5:free", "router": "openrouter", "inference_provider": "Próvider 😀"}
FULL = NEW | {"model_alias_id": "parity-full", "alias": "parity-full", "owner_id": "owner-one", "source": "model_alias", "source_ref": "A/b:c@1",
              "display_name": "Con ñ", "visibility": "public", "description": "", "tags": ["b.1", "a"]}
BREAK = {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}
MEND = {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"}


def post(body, key="parity-alias-key-0099", who=ADMIN, **rest):
    headers = {"Idempotency-Key": key} if key else {}
    return {"method": "POST", "path": AT, "as": who, "body": body, "headers": headers, **rest}


def get(path="", who=ADMIN, **rest):
    return {"method": "GET", "path": AT + path, "as": who, **rest}


def put(path, body, who=ADMIN, **rest):
    return {"method": "PUT", "path": AT + path, "as": who, "body": body, **rest}


def assign(at, **changes):
    return {"concrete_model": "vendor/other", "router": "openrouter", "inference_provider": "p", "expected_updated_at": at} | changes


def turn(status, at):
    return {"status": status, "expected_updated_at": at}


SEEN, NOW = {"$": "made.updated_at"}, {"$": "moved.updated_at"}
OLD = "2020-01-01T00:00:00Z"
STEPS = [
    post(NEW, "parity-alias-key-0001", status=201, save="made"),
    post(NEW, "parity-alias-key-0001", status=201, name="replay"),
    post(NEW | {"owner_id": None, "tags": None}, "parity-alias-key-0001", status=201, name="an absent member is a null one"),
    post(NEW | {"tags": []}, "parity-alias-key-0001", status=409, name="an empty list is not"),
    post(NEW, "parity-alias-key-0002", status=409, name="existing id"),
    post(NEW | {"model_alias_id": "parity-twin"}, "parity-alias-key-0002", status=409, name="existing alias"),
    post(FULL, "parity-alias-key-0003", status=201), post(FULL, "parity-alias-key-0003", status=201, name="replay"),
    post(NEW | {"model_alias_id": "parity-long", "alias": "parity-long", "concrete_model": "v/" + "m" * 250}, status=500, name="longer than its column"),
    post(NEW, None, status=400), post(b"[", status=422), post(NEW | {"x": 1}, status=422), post(NEW | {"model_alias_id": "NO"}, status=422),
    *(post(NEW | {"alias": a}, status=422) for a in ("ab", "Abc", "abc-", "1abc", "a_b", "a" * 65, 5)),
    *(post(NEW | {"concrete_model": m}, status=422) for m in ("novendor", "a/b/c", "/m", "v/", "v:1/m")),
    post(NEW | {"router": "other"}, status=422), post(NEW | {"inference_provider": ""}, status=422), post(NEW | {"inference_provider": "x" * 101}, status=422),
    post(FULL | {"owner_id": "NO"}, status=422), post(FULL | {"source": "mcp"}, status=422), post(FULL | {"source_ref": "/a"}, status=422),
    post(FULL | {"display_name": ""}, status=422), post(FULL | {"visibility": "secret"}, status=422), post(FULL | {"description": "x" * 501}, status=422),
    *(post(FULL | {"tags": t}, status=422) for t in (["a", "a"], ["A"], [""], [1], "a", ["-a"], ["a" * 51], [str(n) for n in range(17)])),
    post(NEW, who=DEMO, status=403), post(NEW, who="", status=401),
    get(status=200), get("?limit=1", status=200), get("?limit=101", status=422), get("?offset=1", status=422), get(who=DEMO, status=403), get(who="", status=401),
    get("/parity-model", status=200), get("/parity%2Dmodel", status=200, name="escaped"), get("/absent-one", status=404), get("/NO", status=422), get("/parity-model", DEMO, status=403), get("/parity-model", "", status=401),
    put("/parity-model/assignment", assign(SEEN), status=200, save="moved"),
    put("/parity-model/assignment", assign(SEEN), status=409, name="stale"),
    put("/absent-one/assignment", assign(SEEN), status=404), put("/NO/assignment", assign(SEEN), status=422),
    *(put("/parity-model/assignment", assign(NOW, **c), status=422) for c in (
        {"router": "x"}, {"concrete_model": "x"}, {"inference_provider": ""}, {"x": 1}, {"expected_updated_at": "2026-01-01"}, {"expected_updated_at": None})),
    put("/parity-model/assignment", b"", status=422), put("/parity-model/assignment", assign(NOW), DEMO, status=403), put("/parity-model/assignment", assign(NOW), "", status=401),
    put("/parity-model/status", turn("active", OLD), status=409, name="stale"),
    put("/parity-model/status", turn("paused", NOW), status=422), put("/NO/status", turn("active", NOW), status=422), put("/absent-one/status", turn("active", NOW), status=404),
    put("/parity-model/status", turn("inactive", NOW), DEMO, status=403), put("/parity-model/status", turn("inactive", NOW), "", status=401),
    BREAK, put("/parity-model/status", turn("inactive", NOW), status=503, name="no audit, no change"),
    put("/parity-model/assignment", assign(NOW, concrete_model="v/lost"), status=503), put("/absent-one/status", turn("active", NOW), status=503),
    post(NEW | {"model_alias_id": "parity-lost", "alias": "parity-lost"}, "parity-alias-key-0004", status=503), MEND,
    put("/parity-model/status", turn("active", NOW), status=200, save="moved", name="the same status is a change too"),
    put("/parity-model/status", turn("inactive", NOW), status=200),
    get("/parity-model", status=404, name="an inactive alias is not found"), put("/parity-model/status", turn("active", NOW), status=404),
    get(status=200),
]
