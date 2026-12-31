

ADMIN, DEMO = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"]
OF_DEMO = "/v1/principals/demo-human/credentials"
FAR = "2099-01-01T00:00:00+02:00"
SETUP_SQL = """
INSERT INTO credentials VALUES ('credential-expired', 'demo-human', 'sre_expd', 'x', 'active', '2020-01-01Z', '2021-01-01Z', NULL);
INSERT INTO credentials VALUES ('credential-locked', 'demo-human', 'sre_lckd', 'x', 'active', '2020-01-02Z', NULL, NULL);
"""
BREAK = {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}
MEND = {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"}


def post(path, body, key, who=ADMIN, **rest):
    headers = {"Idempotency-Key": key} if key else {}
    return {"method": "POST", "path": path, "as": who, "body": body, "headers": headers, **rest}


def get(path, who=ADMIN, **rest):
    return {"method": "GET", "path": path, "as": who, **rest}


def revoke(credential, who=ADMIN, **rest):
    return {"method": "DELETE", "path": f"/v1/credentials/{credential}", "as": who, **rest}


def rotation(credential):
    return f"/v1/credentials/{credential}/rotation"


STEPS = [
    post(OF_DEMO, {}, "parity-credential-0001", status=201, save="made"),
    get("/v1/whoami", "${made.key}", status=200, name="the issued key authenticates"),
    post(OF_DEMO, {"expires_at": None}, "parity-credential-0001", status=201, name="replay, without the key"),
    post(OF_DEMO, {"expires_at": FAR}, "parity-credential-0001", status=409, name="same key, other payload"),
    post(OF_DEMO, {"expires_at": FAR}, "parity-credential-0002", status=201, name="keeps the offset", save="dated"),
    post(OF_DEMO, {"expires_at": "2099-01-01 00:00:00.25z"}, "parity-credential-0003", status=201),
    post(OF_DEMO, {"expires_at": "2099-01-01T00:00-0530"}, "parity-credential-0004", status=201),
    post(OF_DEMO, {"expires_at": "2020-01-01T00:00:00Z"}, "parity-credential-0005", status=500, name="expired at birth"),
    post(OF_DEMO, {}, "parity-credential-0005", status=201, name="a failed issuance does not keep its key"),
    post(OF_DEMO, {}, None, status=400), post(OF_DEMO, {}, "short", status=400),
    post(OF_DEMO, {"x": 1}, "parity-credential-0006", status=422),
    post(OF_DEMO, {"expires_at": 5}, "parity-credential-0006", status=422),
    post(OF_DEMO, {"expires_at": "2099-01-01T00:00:00"}, "parity-credential-0006", status=422),
    post(OF_DEMO, [], "parity-credential-0006", status=422), post(OF_DEMO, b"{", "parity-credential-0006", status=422),
    post("/v1/principals/NO/credentials", {}, "parity-credential-0006", status=422),
    post("/v1/principals/absent-one/credentials", {}, "parity-credential-0006", status=404),
    post(OF_DEMO, {}, "parity-credential-0006", DEMO, status=403), post(OF_DEMO, {}, "parity-credential-0006", "", status=401),
    get(OF_DEMO, status=200), get(OF_DEMO + "?limit=2", status=200), get(OF_DEMO + "?limit=0", status=422),
    get(OF_DEMO + "?page=2", status=422), get("/v1/principals/NO/credentials", status=422),
    get("/v1/principals/absent-one/credentials", status=404), get("/v1/principals/admin-human/credentials", status=200, name="a seeded prefix"),
    get(OF_DEMO, DEMO, status=404, name="a denial reads as missing"), get(OF_DEMO, "", status=401),
    post(rotation("${made.credential.credential_id}"), {"expires_at": FAR}, "parity-rotation-00001", status=201, save="turned"),
    get("/v1/whoami", "${made.key}", status=401, name="the old key is out"),
    get("/v1/whoami", "${turned.issuance.key}", status=200, name="the new key is in"),
    post(rotation("${made.credential.credential_id}"), {"expires_at": FAR}, "parity-rotation-00001", status=201, name="replay"),
    post(rotation("${made.credential.credential_id}"), {}, "parity-rotation-00001", status=409, name="same key, other payload"),
    post(rotation("${made.credential.credential_id}"), {}, "parity-rotation-00002", status=409, name="already revoked"),
    post(rotation("credential-expired"), {}, "parity-rotation-00003", status=409, name="active but expired"),
    post(rotation("credential-locked"), {"expires_at": "2020-06-01T00:00:00Z"}, "parity-rotation-00004", status=409, name="no replacement"),
    post(rotation("credential-locked"), {}, "parity-rotation-00004", status=201, name="the failure rolled back"),
    post(rotation("credential-locked"), {}, None, status=400), post(rotation("NO"), {}, "parity-rotation-00005", status=422),
    post(rotation("credential-locked"), {"key": 1}, "parity-rotation-00005", status=422),
    post(rotation("absent-one"), {}, "parity-rotation-00005", status=404),
    post(rotation("credential-locked"), {}, "parity-rotation-00005", DEMO, status=403),
    post(rotation("credential-locked"), {}, "parity-rotation-00005", "", status=401),
    revoke("${dated.credential.credential_id}", status=204), revoke("${dated.credential.credential_id}", status=204, name="again"),
    get("/v1/whoami", "${dated.key}", status=401), revoke("absent-one", status=404), revoke("NO", status=422),
    revoke("credential-expired", DEMO, status=403), revoke("credential-expired", "", status=401),
    BREAK, get(OF_DEMO, status=503, name="no audit, no answer"), MEND,
    {"sql": "UPDATE principals SET status = 'inactive' WHERE principal_id = 'demo-human'"},
    get(OF_DEMO, DEMO, status=401, name="an inactive caller"),
]
