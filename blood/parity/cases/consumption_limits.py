ADMIN, DEMO = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"]
AT = "/v1/consumption-limits"
BIG = 9223372036854775807
BREAK = {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}
MEND = {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"}


def policy(version, tokens=None, usd=None):
    return {"expected_version": version, "incident_token_limit": tokens, "monthly_usd_limit": usd}


def put(body, key="parity-limits-key-0099", who=ADMIN, headers={}, **rest):
    headers = ({"Idempotency-Key": key} if key else {}) | headers
    return {"method": "PUT", "path": AT, "as": who, "body": body, "headers": headers, **rest}


def get(who=ADMIN, **rest):
    return {"method": "GET", "path": AT, "as": who, **rest}


AMOUNTS = ["10.50", "0", "0.0", "100", "0.000000000001", "12345678901234567890.123456789012", "7.10"]
STEPS = [
    get(status=200), get(DEMO, status=403), get("", status=401, name="challenged"), {"method": "GET", "path": AT + "?x=1", "as": ADMIN, "status": 200},
    put(policy(0, 1000, "25.00"), "parity-limits-key-0001", status=200), get(status=200),
    put(policy(0, 1000, "25.00"), "parity-limits-key-0001", status=200, name="replay"),
    put(policy(0, 1000, "25"), "parity-limits-key-0001", status=409, name="same key, other payload"),
    put(policy(0, 5), "parity-limits-key-0002", status=409, name="stale version"), get(status=200),
    *(step for n, usd in enumerate(AMOUNTS) for step in (put(policy(n + 1, None, usd), f"parity-limits-usd-{n:04}", status=200), get(status=200))),
    put(policy(8, BIG), "parity-limits-key-0003", status=200), put(policy(9), "parity-limits-key-0004", status=200, name="no limits"),
    put(policy(10), None, status=400), put(policy(10), "short", status=400),
    *(put(policy(10, 1, usd), status=422) for usd in ("01", ".5", "1.", "-1", "1e3", "", 5, "1.1234567890123", "123456789012345678901", " 1", "1\n")),
    *(put(policy(v, t), status=422) for v, t in ((-1, 1), (None, 1), (1.0, 1), (True, 1), ("1", 1), (BIG + 1, 1), (1, -1), (1, 1.5), (1, False), (1, BIG + 1))),
    put({"expected_version": 10, "monthly_usd_limit": None}, status=422), put({"expected_version": 10, "incident_token_limit": None}, status=422),
    put(policy(10) | {"x": 1}, status=422), put([], status=422), put("text", status=422),
    put(b"null", status=422, name="a null body is a missing one"), put(b"", status=422), put(None, status=422),
    *(put(raw, status=422, name=repr(raw)) for raw in (
        b"{not json", b"{", b'{"a"', b'{"a":1,}', b"[1,]", b"[1 2]", b"nul", b'"abc', b'"a\\x"', b'"a\\u12"', b'"a\nb"', b'{"a":1} x', b"  x", b"01", b"-", b'{"\xf0\x9f\x98\x80":x}', b"NaN")),
    put(b'"\xff"', status=400, name="not UTF-8"),
    put(b'{"expected_version": 10}', headers={"Content-Type": "text/plain"}, status=422), put(b"{", None, headers={"Content-Type": "text/plain"}, status=400),
    put(b"{", headers={"Content-Type": "Application/Merge-Patch+JSON; charset=utf-8"}, status=422),
    put(policy(10), who=DEMO, status=403), put(policy(10), who="", status=401),
    BREAK, put(policy(10, 77), "parity-limits-key-0005", status=503, name="no audit, no change"), get(status=503), MEND, get(status=200),
    {"sql": f"UPDATE consumption_limit_policies SET version = {BIG}"}, put(policy(BIG), "parity-limits-key-0006", status=409, name="the last version"),
    {"sql": "DELETE FROM consumption_limit_policies"}, get(status=503, name="no policy"), put(policy(10), "parity-limits-key-0007", status=503),
]
