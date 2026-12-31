ADMIN, DEMO, AGENT = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"], ENV["INCIDENT_HARNESS_API_KEY"]
AT = "/v1/bok/collections/versions"


def chunk(section="s-1", index=0, content="Restart the señal 😀 \u007f\u0001 \"now\"\n"):
    return {"section_id": section, "chunk_index": index, "content": content}


def document(name="doc-b", *chunks):
    return {"document_id": name, "title": "Título", "source_ref": "repo://x", "chunks": list(chunks) or [chunk("s-2"), chunk("s-1", 1), chunk("s-1", 0, "first")]}


NEW = {"collection_id": "1-parity", "version": "1.0.0", "display_name": "Parity ñ", "description": "", "documents": [document(), document("doc-a", chunk())]}
SETUP_SQL = """
INSERT INTO grants VALUES ('grant-agent-writes', 'incident-harness', 'admin.write', 'administrative_control', 'catalog', 'allow', 'active', now());
INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags)
 VALUES ('bok_collection', 'taken@1.0.0', 'draft', 'owner-one', 'bok', 'taken@1.0.0', 'T', 'private', '', '[]');
"""
BREAK = {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}
MEND = {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"}


def post(body, key="parity-bok-key-0099", who=ADMIN, **rest):
    headers = {"Idempotency-Key": key} if key else {}
    return {"method": "POST", "path": AT, "as": who, "body": body, "headers": headers, **rest}


def get(path, who=ADMIN, **rest):
    return {"method": "GET", "path": "/v1/bok/collections/" + path, "as": who, **rest}


def docs(*documents, **changes):
    return NEW | {"documents": list(documents)} | changes


FULL = docs(*(document(f"doc-{d}", *(chunk("s", i, "ñ" * 400) for i in range(50))) for d in range(20)), version="2.0.0")
STEPS = [
    post(NEW, "parity-bok-key-0001", status=201), post(NEW, "parity-bok-key-0001", status=200, name="replay"),
    post(NEW, "parity-bok-key-0002", status=200, name="the same content under another key"),
    post(NEW | {"description": "x"}, "parity-bok-key-0001", status=409, name="same key, other payload"),
    post(NEW | {"description": "x"}, "parity-bok-key-0003", status=409, name="other content"),
    post(NEW | {"documents": NEW["documents"][::-1]}, "parity-bok-key-0003", status=409, name="another order is other content"),
    post(NEW | {"collection_id": "taken"}, "parity-bok-key-0003", status=409, name="another entry in the catalog"),
    post(FULL, "parity-bok-key-0004", status=201, name="as large as it may be"),
    post(NEW | {"version": "5.0.0"}, "parity-bok-agent-001", AGENT, status=403, name="an agent may not publish"),
    post(NEW, None, status=400), post(b"", status=422), post(NEW | {"x": 1}, status=422), post(NEW | {"collection_id": "-a"}, status=422), post(NEW | {"collection_id": "a" * 101}, status=422),
    post(NEW | {"version": "1.0"}, status=422), post(NEW | {"display_name": ""}, status=422), post(NEW | {"description": "x" * 501}, status=422), post(NEW | {"description": None}, status=422),
    post(docs(), status=422), post(docs(*(document(f"d-{n}") for n in range(21))), status=422), post(docs(document(), document()), status=422),
    post(docs(document() | {"chunks": []}), status=422), post(docs(document("d", *(chunk("s", 0, "x"), chunk("s", 0, "y")))), status=422),
    post(docs(document("d", *(chunk(f"s-{n}") for n in range(51)))), status=422), post(docs(document() | {"title": ""}), status=422), post(docs(document() | {"source_ref": "x" * 501}), status=422),
    post(docs(document() | {"x": 1}), status=422), post(docs(document("A")), status=422), post(docs("x"), status=422),
    *(post(docs(document("d", c)), status=422) for c in (chunk("S"), chunk("s", -1), chunk("s", 50), chunk("s", True), chunk("s", 1.0), chunk(content=""), chunk(content="x" * 4001),
      chunk(content=" \t\n\u00a0\u3000\u001c\u0085"), chunk(content=None), chunk() | {"x": 1})),
    post(docs(document("d", chunk(content="\u200b")), version="6.0.0"), "parity-bok-key-0005", status=201, name="not a blank"),
    post(NEW, who=DEMO, status=403), post(NEW, who="", status=401),
    get("1-parity/versions/1.0.0", status=200), get("1-parity/versions/2.0.0", status=200), get("1-parity/versions/9.0.0", status=404), get("A/versions/1.0.0", status=422), get("a/versions/1.0", status=422),
    get("1-parity/versions/1.0.0", DEMO, status=403), get("1-parity/versions/1.0.0", "", status=401),
    BREAK, post(NEW | {"version": "7.0.0"}, "parity-bok-key-0006", status=503, name="no audit, no version"), MEND, get("1-parity/versions/7.0.0", status=404),
    {"sql": "DELETE FROM resources WHERE resource_id = '1-parity@1.0.0'"}, post(NEW, "parity-bok-key-0007", status=201, name="its catalog entry was lost"),
    {"sql": "UPDATE resources SET status = 'inactive' WHERE resource_id = '1-parity@1.0.0'"}, post(NEW, "parity-bok-key-0008", status=200, name="activates its entry"),
    {"sql": "UPDATE bok_collection_versions SET status = 'inactive' WHERE version = '6.0.0'"},
    post(docs(document("d", chunk(content="\u200b")), version="6.0.0"), "parity-bok-key-0009", status=500, name="a withdrawn version"),
    {"sql": "UPDATE bok_section_chunks SET content = 'changed' WHERE version = '1.0.0' AND document_id = 'doc-a'"}, post(NEW, "parity-bok-key-0010", status=409, name="its content was changed"),
]
