ADMIN, DEMO = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"]
AT = "/v1/catalog/resources"
SHOWN = {"display_name": "Con ñ 😀", "visibility": "public", "description": "", "tags": ["z", "a.1"]}
NEW = {"resource_type": "mcp_server", "resource_id": "Srv:1@x", "owner_id": "owner-one", "source": "mcp", "source_ref": "ref.1", "status": "registered", "discoverability": SHOWN}
SETUP_SQL = "INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags) VALUES " + ",".join(
    f"('skill', '{name}', '{status}', '{owner}', 'skill', '{name}', 'S', '{visibility}', '', {tags})" for name, status, owner, visibility, tags in (
        ("hidden-one", "active", "owner-one", "hidden", "'[]'"), ("asleep-one", "inactive", "owner-one", "public", "'[]'"),
        ("gone-one", "revoked", "owner-one", "public", "'[]'"), ("null-tags", "active", "owner-one", "public", "NULL"),
        ("json-null-tags", "active", "owner-one", "public", "'null'"), ("number-tags", "active", "owner-one", "public", "'5'"),
        ("text-tags", "active", "owner-one", "public", "'\"abc\"'"), ("object-tags", "active", "owner-one", "public", "'{\"k\": 1, \"a\": 2}'"),
        ("twice-tags", "active", "owner-one", "public", "'[\"a\", \"a\"]'"), ("odd-state", "indexing", "owner-one", "public", "'[]'"),
        ("odd-owner", "active", "X", "public", "'[]'"), ("a/b", "active", "owner-one", "public", "'[]'")))
BREAK = {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}
MEND = {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"}


def post(body, key="parity-catalog-key-0099", who=ADMIN, **rest):
    headers = {"Idempotency-Key": key} if key else {}
    return {"method": "POST", "path": AT, "as": who, "body": body, "headers": headers, **rest}


def get(path="", who=ADMIN, **rest):
    return {"method": "GET", "path": AT + path, "as": who, **rest}


KINDS = [("mcp_tool", "mcp", "revoked"), ("skill", "skill", "draft"), ("bok_collection", "bok", "indexing"),
         ("incident_workflow", "incident_workflow", "active"), ("service_operation", "deploy_executor", "inactive")]
STEPS = [
    post(NEW, "parity-catalog-key-0001", status=201), post(NEW, "parity-catalog-key-0001", status=201, name="replay"),
    post(NEW | {"status": "active"}, "parity-catalog-key-0001", status=409, name="same key, other payload"),
    post(NEW, "parity-catalog-key-0002", status=409, name="existing resource"),
    *(post(NEW | {"resource_type": k, "resource_id": "of-" + k, "source": s, "status": t}, f"parity-catalog-{k}", status=201) for k, s, t in KINDS),
    *(post(NEW | {"resource_type": k, "resource_id": "no-" + k, "source": "model_alias", "status": t}, status=422) for k, s, t in KINDS),
    *(post(NEW | {"resource_type": k, "resource_id": "no-" + k, "source": s, "status": "published" if k != "skill" else "indexing"}, status=422) for k, s, t in KINDS),
    post(NEW | {"resource_type": "llm_model", "source": "model_alias", "status": "active"}, status=422), post(NEW | {"resource_type": "administrative_control"}, status=422),
    post(NEW, None, status=400), post(b"{]", status=422), post(NEW | {"x": 1}, status=422), post(NEW | {"resource_id": ".a"}, status=422),
    post(NEW | {"resource_id": "a" * 201}, status=422), post(NEW | {"resource_id": "a b"}, status=422), post(NEW | {"source_ref": ""}, status=422), post(NEW | {"owner_id": "X"}, status=422),
    *(post(NEW | {"discoverability": SHOWN | c}, status=422) for c in (
        {"x": 1}, {"display_name": ""}, {"display_name": "x" * 201}, {"visibility": "secret"}, {"description": "x" * 501}, {"description": None}, {"tags": ["a", "a"]}, {"tags": ["É"]}, {"tags": None})),
    post(NEW | {"discoverability": None}, status=422), post(NEW, who=DEMO, status=403), post(NEW, who="", status=401),
    get(status=200), get("?limit=3", status=200), get("?resource_type=skill", status=200), get("?resource_type=skill&limit=4", status=200, name="unreadable rows count for the page"),
    get("?owner_id=owner-one&status=revoked", status=200), get("?visibility=public&status=active", status=200),
    get("?visibility=hidden", status=200), get("?status=inactive", status=200), get("?resource_type=administrative_control", status=422), get("?resource_type=", status=422),
    get("?status=odd", status=422), get("?visibility=secret", status=422), get("?owner_id=X", status=422), get("?limit=0", status=422), get("?cursor=1", status=422),
    get("?visibility=hidden", DEMO, status=403), get(who="", status=401),
    get("/mcp_server/Srv:1@x", status=200), get("/mcp_server/Srv%3A1%40x", status=200, name="escaped"),
    *(get("/skill/" + n, status=404) for n in ("hidden-one", "asleep-one", "number-tags", "twice-tags", "odd-state", "odd-owner", "absent-one")),
    *(get("/skill/" + n, status=200) for n in ("gone-one", "null-tags", "json-null-tags", "text-tags", "object-tags")),
    get("/llm_model/triage-agent", status=200), get("/administrative_control/usage", status=422), get("/robot/x", status=422), get("/skill/.a", status=422), get("/skill/a%20b", status=422),
    # Not compared, because the server's router refuses such a segment before any route sees it:
    # an escaped slash (400, not 404), an escaped control character, and a last dot or space.
    get("/skill/gone-one", DEMO, status=403), get("/skill/gone-one", "", status=401),
    BREAK, post(NEW | {"resource_id": "lost"}, "parity-catalog-key-0003", status=503, name="no audit, no entry"), get("/skill/gone-one", status=503), MEND,
    get("/mcp_server/lost", status=404),
]
