"""POST /v1/responses without limits: validation, refusals, evidence, consumption and failures."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "support"))
import openrouter
from harness import AUDIT_AGAIN, NO_AUDIT, ROUTE, ask, route

AGENT, ADMIN = ENV["INCIDENT_HARNESS_API_KEY"], ENV["ADMIN_HUMAN_API_KEY"]
SETTINGS = openrouter.settings(OPENROUTER_TIMEOUT_SECONDS="10")
SETUP_SQL = ROUTE.format("acme/m-1", "acme")
OK = {"model": "triage-agent", "input": "plain"}
IDS = {"incident_id": "inc_parity", "run_id": "run_parity", "task_id": "task_parity"}
FAILED = {"fallback": 502, "early success": 502, "wrong count": 502, "no attempts": 502, "two selected": 502, "none selected": 502,
          "other provider": 502, "other strategy": 502, "no metadata": 502, "unknown model": 502, "bad model name": 502, "bad id": 502,
          "short id": 502, "model drift": 502, "body error": 502, "incomplete": 502, "not completed": 502, "no output": 502, "empty text": 502,
          "long text": 502, "not an object": 502, "not json": 502, "no body": 502, "408": 504, "504": 504, "429": 503, "500": 503, "529": 503,
          "502 with usage": 503, "404 routing": 503, "404 bare": 502, "400": 502, "302": 502, "dropped": 503, "503 twice": 503,
          "503 charged": 503, "503 then 500": 503}
SLOW = ("slow", "503 then slow", "late 503")


def post(body, status, key=AGENT, **rest):
    return {"method": "POST", "path": "/v1/responses", "as": key, "body": body, "status": status, **rest}


STEPS = [
    *[ask(AGENT, name, FAILED.get(name, 200)) for name in openrouter.ANSWERS if name not in SLOW],
    post(OK | IDS, 200, name="with identifiers"), post(OK | {"input": "408"} | IDS, 504),
    post(OK | {"input": "ñ" * 65_536}, 200), post(OK | {"input": "x" * 65_537}, 422), post(OK | {"input": ""}, 422),
    post(OK | {"input": 5}, 422), post(OK | {"extra": 1}, 422), post(OK | {"incident_id": None}, 422), post(OK | {"run_id": "NO"}, 422),
    post(OK | {"model": "Bad"}, 422), post(OK | {"model": "ab"}, 422), post(OK | {"model": "abc-"}, 422), post(OK | {"model": "a_b"}, 422),
    post({"model": "triage-agent"}, 422), post([], 422), post(b"{no", 422), post(None, 422), post(b"", 422), post(b"null", 422),
    post(b'{"model":"nope","model":"triage-agent","input":"plain"}', 200, name="repeated key"),
    post(OK, 422, headers={"Content-Type": "text/plain"}), post(OK, 422, headers={"Content-Type": "application/json/x"}),
    post(OK, 200, headers={"Content-Type": "application/vnd.x+json; charset=utf-8"}), post(OK, 200, headers={"Content-Type": ""}),
    post(OK, 200, headers={"X-Request-ID": "0b8f7f0e-3f0b-4a53-9f0b-6a0d5f1f2a11"}),
    post(OK | IDS, 401, key=""), post(OK, 401, key="sre_" + "x" * 40), post(OK | IDS, 403, key=ADMIN), post(OK | {"model": "no-such-alias"}, 403),
    {"sql": "UPDATE resources SET status = 'inactive' WHERE resource_id = 'triage-agent'"}, post(OK, 403, name="inactive alias"),
    {"sql": "UPDATE resources SET status = 'active' WHERE resource_id = 'triage-agent'"},
    {"sql": "UPDATE principals SET status = 'inactive' WHERE principal_id = 'incident-harness'"}, post(OK, 401, name="inactive principal"),
    {"sql": "UPDATE principals SET status = 'active' WHERE principal_id = 'incident-harness'"},
    route(provider="Acme Cloud"), post(OK, 503, name="provider name out of the rules"),
    route(model="no-slash"), post(OK | IDS, 503, name="stored model out of the rules"), route(),
    {"sql": "UPDATE consumption_limit_policies SET incident_token_limit = 100000, version = 3"}, post(OK, 429, name="a limit without a catalog"),
    {"sql": "UPDATE consumption_limit_policies SET incident_token_limit = NULL, monthly_usd_limit = 1, version = 4"}, post(OK, 429),
    {"sql": "ALTER TABLE consumption_limit_policies RENAME TO parity_policies"}, post(OK, 500, name="limits cannot be read"),
    {"sql": "ALTER TABLE parity_policies RENAME TO consumption_limit_policies"},
    {"sql": "DELETE FROM consumption_limit_policies"}, post(OK, 503, name="no policy"),
    {"sql": "INSERT INTO consumption_limit_policies VALUES (1, 5, NULL, NULL, now())"}, post(OK, 200),
    {"sql": "ALTER TABLE grants RENAME TO parity_grants"}, post(OK | IDS, 503, name="grants cannot be read"),
    {"sql": "ALTER TABLE parity_grants RENAME TO grants"},
    {"sql": NO_AUDIT}, post(OK, 503, name="answer without an audit"), post(OK | {"input": "504"}, 503, name="keeps Retry-After"),
    post(OK, 503, key=""), post([], 503), {"sql": AUDIT_AGAIN},
    {"sql": "ALTER TABLE request_attributions RENAME TO parity_attributions"}, post(OK, 503, name="no attribution, no audit"),
    {"sql": "ALTER TABLE parity_attributions RENAME TO request_attributions"},
]
