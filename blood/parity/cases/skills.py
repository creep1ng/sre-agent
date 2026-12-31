ADMIN, DEMO, AGENT = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"], ENV["INCIDENT_HARNESS_API_KEY"]
MANIFEST = {"display_name": "Señal 😀", "description": "What it does", "instructions": "Read.\n\tThen \"act\".", "dependencies": []}
NEW = {"skill_id": "parity-skill", "version": "1.0.0", "owner_id": "owner-one", "manifest": MANIFEST}
OLD = "2020-01-01T00:00:00Z"


def entry(name, status, owner="owner-one", tags="'[\"x\"]'"):
    return f"('skill', '{name}', '{status}', '{owner}', 'skill', 'elsewhere', 'Before', 'public', 'b', {tags}, '{OLD}')"


SETUP_SQL = "INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags, updated_at) VALUES " + ",".join((
    entry("from-draft@1.0.0", "draft"), entry("not-mine@1.0.0", "draft", "owner-two"), entry("past-it@1.0.0", "active")))
BREAK = {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}
MEND = {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"}


def post(body, key="parity-skill-key-0099", who=ADMIN, **rest):
    headers = {"Idempotency-Key": key} if key else {}
    return {"method": "POST", "path": "/v1/skills/versions", "as": who, "body": body, "headers": headers, **rest}


def get(path, who=ADMIN, **rest):
    return {"method": "GET", "path": "/v1/skills/" + path, "as": who, **rest}


def put(path, status_, at, who=ADMIN, **rest):
    return {"method": "PUT", "path": f"/v1/skills/{path}/status", "as": who, "body": {"status": status_, "expected_updated_at": at}, **rest}


def manifest(**changes):
    return NEW | {"manifest": MANIFEST | changes}


def needs(*pairs):
    return manifest(dependencies=[{"skill_id": s, "version": v} for s, v in pairs])


SKILL, SEEN, NOW = "parity-skill/1.0.0", {"$": "made.created_at"}, {"$": "live.updated_at"}
STEPS = [
    get("versions", status=405), post(NEW, "parity-skill-key-0001", status=201, save="made"),
    post(NEW, "parity-skill-key-0001", status=201, name="replay"), post(NEW, "parity-skill-key-0002", status=201, name="the same content under another key"),
    post(NEW | {"version": "1.0.1"}, "parity-skill-key-0001", status=409, name="same key, other payload"),
    post(manifest(description="Other"), "parity-skill-key-0003", status=409, name="other content"),
    post(NEW | {"owner_id": "owner-two"}, "parity-skill-key-0003", status=409, name="other owner"),
    post(NEW | {"skill_id": "from-draft"}, "parity-skill-key-0004", status=201, name="its entry was a draft"),
    post(NEW | {"skill_id": "not-mine"}, "parity-skill-key-0005", status=409), post(NEW | {"skill_id": "past-it"}, "parity-skill-key-0005", status=409),
    post(needs(("other-skill", "0.0.1"), ("other-skill", "0.0.1")) | {"version": "2.0.0"}, "parity-skill-key-0006", status=201, name="with dependencies"),
    post(manifest(instructions="x" * 16384) | {"version": "3.0.0"}, "parity-skill-key-0007", status=201, name="as long as it may be"),
    post(manifest(instructions="x" * 16385), status=422), post(manifest(instructions="é" * 8193), status=422, name="too many bytes"),
    post(manifest(instructions="é" * 8192) | {"version": "3.0.0"}, status=422, name="too long once escaped"), post(manifest(instructions=""), status=422),
    post(manifest(display_name=""), status=422), post(manifest(display_name="x" * 201), status=422), post(manifest(description=""), status=422), post(manifest(description="x" * 501), status=422),
    post(manifest(extra=1), status=422), post(manifest(dependencies=None), status=422), post(needs(("abc", "1.0.0")), status=422), post(needs(("abcd", "1.0")), status=422),
    post(needs(*[("abcd", "1.0.0")] * 17), status=422), post(manifest(dependencies=[{"skill_id": "abcd", "version": "1.0.0", "path": "/x"}]), status=422),
    *(post(NEW | {"skill_id": s}, status=422) for s in ("abc", "abc-", "Abcd", "a_bcd", "a" * 65)), *(post(NEW | {"version": v}, status=422) for v in ("1", "01.0.0", "1.0.0-a", "1.0." + "1" * 32)),
    post(NEW | {"owner_id": "X"}, status=422), post(NEW | {"manifest": []}, status=422), post(b"x", status=422), post(NEW, None, status=400), post(NEW, who=DEMO, status=403), post(NEW, who="", status=401),
    get(SKILL, status=200), get("parity-skill/9.0.0", status=404), get("abc/1.0.0", status=422), get("parity-skill/1.0", status=422), get(SKILL, DEMO, status=403), get(SKILL, "", status=401),
    get(SKILL + "/status", status=404, name="only published"), get("absent-one/1.0.0/status", status=404), get("abc/1.0.0/status", status=422), get(SKILL + "/status", DEMO, status=403), get(SKILL + "/status", "", status=401),
    put(SKILL, "active", OLD, status=409, name="stale"), put(SKILL, "active", SEEN, status=200, save="live"), put(SKILL, "active", NOW, status=200, name="nothing to change"),
    put(SKILL, "active", SEEN, status=409, name="nothing to change, but stale"), get(SKILL + "/status", status=200),
    BREAK, put(SKILL, "inactive", NOW, status=503, name="no audit, no change"), put("absent-one/1.0.0", "active", NOW, status=503),
    post(NEW | {"version": "4.0.0"}, "parity-skill-key-0008", status=503, name="no audit, no version"), MEND, get(SKILL + "/status", status=200),
    put(SKILL, "inactive", NOW, status=200), get(SKILL + "/status", status=200), get(SKILL, status=404, name="an inactive version is not found"),
    put("absent-one/1.0.0", "active", NOW, status=404), put("abc/1.0.0", "active", NOW, status=422), put(SKILL, "published", NOW, status=422),
    {"method": "PUT", "path": f"/v1/skills/{SKILL}/status", "as": ADMIN, "body": b"", "status": 422},
    put(SKILL, "active", NOW, DEMO, status=403), put(SKILL, "active", NOW, "", status=401),
    {"sql": "UPDATE resources SET tags = '5' WHERE resource_id = 'parity-skill@2.0.0'"}, get("parity-skill/2.0.0", status=404, name="an unreadable entry"), get("parity-skill/2.0.0/status", status=500),
]
