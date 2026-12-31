DEMO, AGENT = ENV["DEMO_HUMAN_API_KEY"], ENV["INCIDENT_HARNESS_API_KEY"]
TEXTS = [
    ("doc-b", "s-1", 0, "Restart the payment service."), ("doc-b", "s-1", 1, "Restart the payment service."), ("doc-a", "s-2", 0, "Restart the payment service."),
    ("doc-a", "s-10", 0, "Restart the payment service."), ("doc-a", "s-3", 0, "The payment queue: restart it, then restart payment workers and restart payment proxies."),
    ("doc-a", "s-4", 0, "Payments fail when the long and winding queue of the old broker is full, so somebody must at last restart it."),
    ("doc-a", "s-5", 0, "Rolling back a deployment, señal 😀 \"quoted\""), ("doc-b", "s-6", 0, "Nothing of note"),
]
# version: (state of the version, state of its entry or None)
VERSIONS = {"1.0.0": ("active", "active"), "2.0.0": ("indexing", "active"), "3.0.0": ("active", "inactive"), "4.0.0": ("active", None), "5.0.0-rc.1+b": ("active", "active")}
SETUP_SQL = ""
for version, (state, entry) in VERSIONS.items():
    SETUP_SQL += f"INSERT INTO bok_collection_versions VALUES ('notes', '{version}', 'owner-one', '{state}', repeat('a', 64), 'N', '', 'private', now(), now());"
    if entry:
        SETUP_SQL += f"""INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags)
          VALUES ('bok_collection', 'notes@{version}', '{entry}', 'owner-one', 'bok', 'notes@1.0.0', 'N', 'private', '', '[]');"""
        for action in ("bok.search", "bok.read"):
            SETUP_SQL += f"INSERT INTO grants VALUES ('g-{action[4:]}-{version[0]}', 'incident-harness', '{action}', 'bok_collection', 'notes@{version}', 'allow', 'active', now());"
    for name in ("doc-a", "doc-b"):
        SETUP_SQL += f"INSERT INTO bok_documents VALUES ('notes', '{version}', '{name}', 'Title of {name}', 'repo://{name}', repeat('b', 64));"
    for name, section, index, content in TEXTS:
        SETUP_SQL += f"INSERT INTO bok_section_chunks VALUES ('notes', '{version}', '{name}', '{section}', {index}, '{content}');"


def find(body, at="notes/versions/1.0.0", who=AGENT, **rest):
    body = {"query": body} if isinstance(body, str) else body
    return {"method": "POST", "path": f"/v1/bok/collections/{at}/search", "as": who, "body": body, **rest}


def read(chunk="doc-a/s-5/0", at="notes/versions/1.0.0", who=AGENT, **rest):
    return {"method": "GET", "path": f"/v1/bok/collections/{at}/chunks/{chunk}", "as": who, **rest}


QUERIES = ["restart payment", "restart", "\"payment service\"", "payment -service", "broker or deployment", "señal", "the", "nothing-matches-this", "😀", "restart & | ! ( :*", "'; DROP", "x" * 300, "a\u0000b"]
BODIES = [
    {}, {"query": ""}, {"query": "é" * 301}, {"query": 5}, {"query": None}, {"query": ["a"], "limit": "3"}, {"query": "a", "limit": 0}, {"query": "a", "limit": 21}, {"query": "a", "limit": 1.0},
    {"query": "a", "limit": 1.5}, {"query": "a", "limit": True}, {"query": "a", "limit": None}, {"query": "a", "limit": 10**30}, {"query": "a", "limit": -(10**30)}, {"query": "a", "y": {"b": [1]}, "x": 1},
    [], [{"query": "a"}], b'"text"', 5, True, b"null", b"", b"{", b'{"query": "a",}', b'{"query": "a", "query": 1, "z": 1, "z": 2}', b"nope", b"[1 2]",
]
STEPS = [
    *(find(q, status=200 if "\u0000" not in q else 503) for q in QUERIES), *(find({"query": "restart", "limit": n}, status=200) for n in (1, 2, 20)),
    *(find(b, status=422) for b in BODIES), find({}, "NO/versions/-1", status=422, name="path and body problems together"), find("a", "notes/versions/" + "1" * 65, status=422),
    find(b'"\xff"', status=400), find(b"abc", headers={"Content-Type": "text/plain"}, status=422),
    read(status=200), read("doc-b/s-1/1", status=200), read("doc-b/s-1/2", status=404), read("doc-c/s-1/0", status=404), read("doc-a/s-5/%200_0.0", status=200, name="a lenient integer"),
    *(read(f"doc-a/s-5/{n}", status=422) for n in ("-1", "x", "1.5", "1000001", "9" * 30, "-" + "9" * 30, "1__0", "%C3%A9")), read("doc-a/s-5/1000000", status=404),
    read("A/_/x", "NO/versions/_", status=422, name="every problem"),
    find("restart", "notes/versions/5.0.0-rc.1+b", status=200), find("restart", "notes/versions/2.0.0", status=503, name="not active yet"), read(at="notes/versions/2.0.0", status=503),
    find("restart", "notes/versions/3.0.0", status=403), find("restart", "notes/versions/4.0.0", status=403), read(at="absent/versions/1.0.0", status=403),
    find("restart", who=DEMO, status=403), read(who=DEMO, status=403), find("restart", who="", status=401), read(who="", status=401), read(who="sre_" + "x" * 40, status=401),
    {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}, find("restart", status=503, name="no audit, no answer"), read("doc-c/s-1/0", status=503),
    {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"},
    {"sql": "ALTER TABLE bok_documents RENAME TO bok_away"}, find("restart", status=503, name="storage fails after the grant"), {"sql": "ALTER TABLE bok_away RENAME TO bok_documents"},
    {"sql": "ALTER TABLE grants RENAME TO grants_away"}, read(status=503, name="storage fails before it"), {"sql": "ALTER TABLE grants_away RENAME TO grants"},
    {"sql": "UPDATE principals SET status = 'inactive' WHERE principal_id = 'incident-harness'"}, find("restart", status=401, name="an inactive caller"), read(status=401),
]
