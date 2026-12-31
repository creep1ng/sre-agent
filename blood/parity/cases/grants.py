ADMIN, DEMO = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"]
OVER = {"resource_type": "llm_model", "resource_id": "triage-agent"}
NEW = {"grant_id": "parity-grant", "principal_id": "demo-human", "action": "invoke", "resource": OVER, "effect": "allow"}
SETUP_SQL = """
INSERT INTO principals SELECT 'asleep-one', kind, display_name, 'inactive', created_at, updated_at FROM principals WHERE principal_id = 'demo-human';
INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags) VALUES
 ('skill', 'draft-skill@1.0.0', 'draft', 'owner-one', 'skill', 'draft-skill@1.0.0', 'D', 'private', '', '[]'),
 ('skill', 'live-skill@1.0.0', 'active', 'owner-one', 'skill', 'live-skill@1.0.0', 'L', 'private', '', '[]'),
 ('mcp_server', 'some-server', 'active', 'owner-one', 'mcp', 'some-server', 'M', 'private', '', '[]'),
 ('mcp_tool', 'some-tool', 'active', 'owner-one', 'mcp', 'some-tool', 'M', 'private', '', '[]'),
 ('bok_collection', 'notes@1.0.0', 'active', 'owner-one', 'bok', 'notes@1.0.0', 'B', 'private', '', '[]'),
 ('incident_workflow', 'incident-response', 'active', 'owner-one', 'incident_workflow', 'incident-response', 'W', 'private', '', '[]'),
 ('service_operation', 'shop:flag.set', 'active', 'owner-one', 'deploy_executor', 'shop:flag.set', 'O', 'private', '', '[]');
"""
BREAK = {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}
MEND = {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"}


def post(body, key="parity-grant-key-0099", who=ADMIN, **rest):
    headers = {"Idempotency-Key": key} if key else {}
    return {"method": "POST", "path": "/v1/grants", "as": who, "body": body, "headers": headers, **rest}


def get(query, who=ADMIN, **rest):
    return {"method": "GET", "path": "/v1/grants" + query, "as": who, **rest}


def revoke(grant, who=ADMIN, **rest):
    return {"method": "DELETE", "path": f"/v1/grants/{grant}", "as": who, **rest}


def over(kind, name, action, number):
    """One admitted action, and the refusal of a refinement of it."""
    body = {**NEW, "grant_id": f"parity-over-{number}", "action": action, "resource": {"resource_type": kind, "resource_id": name}}
    return [post(body, f"parity-grant-over-{number:04}", status=201), post({**body, "action": action + ".more"}, status=422)]


ACTIONS = [("skill", "live-skill@1.0.0", a) for a in ("admin.write", "skill.discovery", "skill.read", "skill.invoke", "invoke")]
ACTIONS += [(k, n, a) for k, n in (("mcp_server", "some-server"), ("mcp_tool", "some-tool")) for a in ("admin.write", "mcp.discovery", "mcp.invoke")]
ACTIONS += [("bok_collection", "notes@1.0.0", a) for a in ("admin.write", "bok.discovery", "bok.search", "bok.read")]
ACTIONS += [("incident_workflow", "incident-response", a) for a in (
    "run.start", "run.read", "run.command", "run.approve", "run.read_context", "alert.read", "alert.triage", "alert.dismiss",
    "alert.associate", "incident.declare", "change.read", "change.write")]
ACTIONS += [("service_operation", "shop:flag.set", "mitigation.execute"), ("administrative_control", "usage", "admin.read"), ("llm_model", "remediation-agent", "admin.read")]

STEPS = [
    post(NEW, "parity-grant-key-0001", status=201, save="made"),
    post(NEW, "parity-grant-key-0001", status=201, name="replay"),
    post(dict(reversed(NEW.items())), "parity-grant-key-0001", status=201, name="replay, members in another order"),
    post(NEW | {"action": "admin.read"}, "parity-grant-key-0001", status=409, name="same key, other payload"),
    post(NEW, "parity-grant-key-0002", status=409, name="repeats the id and the grant"),
    post(NEW | {"grant_id": "parity-other"}, "parity-grant-key-0003", status=409, name="repeats the active grant"),
    revoke("parity-grant", status=204), revoke("parity-grant", status=204, name="again"),
    post(NEW | {"action": "admin.read"}, "parity-grant-key-0004", status=409, name="a revoked grant keeps its id"),
    post(NEW, "parity-grant-key-0001", status=201, name="a replay answers as it was stored"),
    post(NEW | {"grant_id": "parity-other"}, "parity-grant-key-0003", status=201, name="free once revoked"),
    post(NEW, None, status=400), post(NEW, "short", status=400), post(b"nope", status=422), post(None, status=422),
    post(NEW | {"effect": "deny"}, status=422), post(NEW | {"action": "A"}, status=422), post(NEW | {"grant_id": "X"}, status=422),
    post(NEW | {"principal_id": 7}, status=422), post(NEW | {"extra": 1}, status=422), post(NEW | {"resource": "x"}, status=422),
    post(NEW | {"resource": OVER | {"extra": 1}}, status=422), post(NEW | {"resource": OVER | {"resource_type": "robot"}}, status=422),
    post(NEW | {"resource": OVER | {"resource_id": ""}}, status=422), post(NEW | {"resource": OVER | {"resource_id": "é" * 201}}, status=422),
    post(NEW | {"resource": OVER | {"resource_id": "é" * 200}}, status=404),
    post(NEW | {"principal_id": "absent-one"}, status=404), post(NEW | {"principal_id": "asleep-one"}, status=404),
    post(NEW | {"resource": {"resource_type": "skill", "resource_id": "draft-skill@1.0.0"}}, status=404, name="not active"),
    post(NEW | {"grant_id": "parity-free", "action": "bok.read"}, status=422, name="not admitted over the type"),
    post(NEW, who=DEMO, status=403), post(NEW, who="", status=401),
    *(step for number, row in enumerate(ACTIONS) for step in over(*row, number)),
    get("?principal_id=demo-human", status=200), get("?principal_id=demo-human&limit=3", status=200),
    get("?resource_id=triage-agent", status=200), get("?principal_id=absent-one", status=200), get("", status=422),
    get("?principal_id=demo-human&resource_id=triage-agent", status=422), get("?principal_id=", status=422), get("?resource_id=NO", status=422),
    get("?principal_id=demo-human&limit=x", status=422), get("?principal_id=demo-human&next=x", status=422),
    get("?principal_id=absent-one&principal_id=demo-human&limit=1", status=200, name="the last value counts"),
    get("?principal_id=demo-human", DEMO, status=403), get("?principal_id=demo-human", "", status=401),
    revoke("absent-one", status=404), revoke("NO", status=422), revoke("parity-other", DEMO, status=403), revoke("parity-other", "", status=401),
    BREAK, post(NEW | {"grant_id": "parity-lost"}, "parity-grant-key-0005", status=503, name="no audit, no grant"),
    revoke("parity-other", status=503, name="no audit, no revocation"), revoke("absent-one", status=503), MEND,
    get("?resource_id=triage-agent", status=200, name="both rolled back"),
    {"sql": "UPDATE principals SET status = 'inactive' WHERE principal_id = 'demo-human'"},
    post(NEW, "parity-grant-key-0001", status=201, name="a replay does not look at the target again"),
]
