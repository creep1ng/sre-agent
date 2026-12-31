"""GET /v1/audit-events and /v1/audit-events/{id}: filters, bounds, the projection and refusals."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "support"))
import evidence as ev
import openrouter
from harness import AUDIT_AGAIN, NO_AUDIT, ROUTE, ask, get

ADMIN, DEMO, AGENT = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"], ENV["INCIDENT_HARNESS_API_KEY"]
SETTINGS = openrouter.settings(OPENROUTER_TIMEOUT_SECONDS="10")
TASK, TRACE = (ev.ref(ENV["AUDIT_HMAC_KEY"], f"{k}_id", f"{k}_1") for k in ("task", "trace"))
TRACED = ev.event(1, "2025-01-01T10:00:00.5Z", ev.uid(1), ev.COMPLETE).replace('"trace_ref": null', '"trace_ref": ' + __import__("json").dumps(TRACE))
CONTROL = {"resource": {"resource_type": "administrative_control", "resource_ref": ev.REF}, "model_alias_ref": None}
ODD = [(None, "response", 200, {"identity": None}, "responses.create"), (None, "routing", 503, {"model_alias_ref": None}, "responses.create"), (None, "validation", 422, {}, "responses.create"),
       (ev.COMPLETE, "response", 200, CONTROL, "usage.read"), (None, "authorization", 200, CONTROL | {"model_alias_ref": ev.REF}, "usage.read"), (ev.COMPLETE | {"total_tokens": 1}, "response", 200, {}, "responses.create"),
       (None, "audit", 503, {}, "usage.read"),
       # These two keep the contract: a usage read that failed after it was admitted.
       (None, "audit", 503, CONTROL, "usage.read"), (None, "validation", 413, CONTROL, "usage.read")]
SETUP_SQL = ROUTE.format("acme/m-1", "acme") + ";\n" + TRACED + "".join([
    ev.event(2, "2025-01-02", ev.uid(2), event_id="cor_" + ev.uid(2).replace("-4000-", "-4000-")), ev.event(3, "2024-01-02", ev.uid(3), event_id="evt-odd"),
    # Evidence that contradicts its stage, one event a day.
    *[ev.event(n, f"2022-01-{n - 29:02d}", ev.uid(n), used, stage=stage, status=status, subject=ev.SUBJECT | change, operation=operation) for n, (used, stage, status, change, operation) in enumerate(ODD, 30)],
    *[ev.event(n, "2023-01-01", ev.uid(n), ev.COMPLETE) for n in range(100, 201)], *[ev.event(n, "2023-02-01", ev.uid(n)) for n in range(300, 400)],
])
IDS = {"incident_id": "inc_live", "run_id": "run_live", "task_id": "task_live"}
E = "/v1/audit-events"


# The odd events are older than this, and a list that reaches one of them fails.
ALLOW = "decision=allow&from=2026-06-01T00:00:00Z"


def listed(query, status=200, key=ADMIN, **rest):
    return get(key, f"{E}?{query}", status, **({"name": query} | rest))


BAD = ["", "limit=5", "other=1", "decision=maybe", "decision=", "request_id=x", "request_id=" + "0" * 32, "principal_id=NO", "principal_id=", "run_id=", "incident_id=",
       "model_alias_id=", "task_id=", "trace_id=", "from=2025-01-01", "from=2025-01-01T00:00:00", "from=2025-01-01T00:00:00+00:00", "to=2025-02-30T00:00:00Z", "to=2025-01-01T24:00:00Z",
       "from=2025-01-01T00:00:60Z", "from=2025-01-02T00:00:00Z&to=2025-01-02T00:00:00Z", "from=0000-01-01T00:00:00Z",
       *[f"decision=allow&limit={v}" for v in ("0", "101", "-1", "x", "", "1.0", "1__0", "_1")],
       *[f"decision=allow&{name}=1" for name in ("cursor", "page", "offset", "continuation_token", "next", "content", "raw_content", "redacted_content", "include_content")]]
STEPS = [
    ask(AGENT, "plain", ids=IDS, save="one"), ask(AGENT, "408", 504, ids=IDS), ask(ADMIN, "plain", 403), ask("", "plain", 401), ask(AGENT, "plain", 422, ids={"x": 1}),
    listed(ALLOW, save="allowed"), listed("decision=deny"), listed("request_id=${one.request_id}"), listed("principal_id=incident-harness"), listed("principal_id=nobody"),
    listed("model_alias_id=triage-agent"), listed("incident_id=inc_live"), listed("run_id=run_live"), listed("task_id=task_live"), listed("trace_id=trace_1"), listed("trace_id=%C3%B1"),
    listed("incident_id=inc_live&decision=allow&limit=1"), listed("request_id=" + ev.uid(1).upper()), listed("decision=deny&decision=allow&limit=2", name="last value wins"),
    listed("from=2025-01-01T10:00:00.5Z&to=2025-01-02T00:00:00Z"), listed("from=2025-01-01t12:00:00.5000009%2B02:00&to=2025-01-01T10:00:00.500001z"), listed("to=2025-01-01T10:00:00.5Z&from=2024-06-01T00:00:00Z"),
    listed("to=2023-01-15T00:00:00Z"), listed("to=2023-01-15T00:00:00Z&limit=3"), listed("from=2023-01-15T00:00:00Z&to=2023-06-01T00:00:00Z", name="exactly the limit"),
    listed("from=2023-02-01T00:00:00Z&to=2023-06-01T00:00:00Z&limit=%20%2B1_0%20"), listed(ALLOW + "&other=1"), listed("decision=allow", 503, name="reaches a contradiction"),
    listed("from=2024-01-01T00:00:00Z&to=2024-06-01T00:00:00Z", 503, name="an event id out of the contract"),
    *[listed(f"from=2022-01-{day:02d}T00:00:00Z&to=2022-01-{day:02d}T01:00:00Z", 503 if day < 8 else 200) for day in range(1, 10)],
    *[listed(bad, 422) for bad in BAD], listed("decision=allow", 422, body=b"{}"),
    listed("decision=allow", 401, key=""), listed("decision=allow", 403, key=DEMO), listed("", 422, key=""),
    get(ADMIN, E + "/${allowed.items.0.event_id}"), get(ADMIN, E + "/${allowed.items.1.event_id}?foo=1"), get(ADMIN, f"{E}/{ev.uid(1, 9).upper()}"), get(ADMIN, f"{E}/cor_{ev.uid(2)}"),
    get(ADMIN, f"{E}/evt-odd", 503), get(ADMIN, f"{E}/absent-one", 404), get(ADMIN, f"{E}/{ev.uid(9)}", 404), get(ADMIN, f"{E}/NO", 422), get(ADMIN, f"{E}/ab", 422), get(ADMIN, f"{E}/a%20b", 422), get(ADMIN, f"{E}/absent%2Done", 404), get(ADMIN, f"{E}/cor%5F{ev.uid(2)}"),
    *[get(ADMIN, f"{E}/absent-one?{name}=1", 422) for name in ("content", "raw_content", "redacted_content", "include_content")], get(ADMIN, f"{E}/absent-one?cursor=1", 404),
    get(ADMIN, f"{E}/absent-one", 422, body=b"x"), get("", f"{E}/absent-one", 401), get(DEMO, f"{E}/absent-one", 403), {"method": "POST", "path": E, "as": ADMIN, "body": {}, "status": 405},
    {"sql": "UPDATE resources SET status = 'inactive' WHERE resource_id = 'audit'"}, listed("decision=allow", 403), {"sql": "UPDATE resources SET status = 'active' WHERE resource_id = 'audit'"},
    {"sql": "ALTER TABLE grants RENAME TO parity_grants"}, listed("decision=allow", 503), {"sql": "ALTER TABLE parity_grants RENAME TO grants"},
    {"sql": "ALTER TABLE audit_events RENAME COLUMN routing TO parity_routing"}, listed("decision=allow", 503), {"sql": "ALTER TABLE audit_events RENAME COLUMN parity_routing TO routing"},
    {"sql": NO_AUDIT}, listed("decision=allow", 503), listed("", 503), get(ADMIN, f"{E}/absent-one", 503), {"sql": AUDIT_AGAIN},
]
