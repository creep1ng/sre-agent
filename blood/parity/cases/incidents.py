"""One incident from its alert to closure without an investigator, with every refusal on the way."""
SETTINGS = {}
ADMIN, DEMO, AGENT, LIMITED = (ENV[k] for k in ("ADMIN_HUMAN_API_KEY", "DEMO_HUMAN_API_KEY", "INCIDENT_HARNESS_API_KEY", "RESTRICTED_HARNESS_API_KEY"))
ACTIONS = ["run.start", "run.read", "run.command", "run.approve", "run.read_context", "alert.read", "alert.triage", "alert.dismiss", "alert.associate", "incident.declare", "change.read", "change.write"]
GRANTS = [("demo-human", a) for a in ACTIONS] + [("incident-harness", a) for a in ("run.read", "run.approve", "alert.dismiss", "alert.read")] + [("admin-human", a) for a in ("run.read", "alert.read", "incident.declare")]
SETUP_SQL = """
INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags)
VALUES ('incident_workflow','incident-response','active','incident-owner','incident_workflow','incident-response','Workflow','private','', '[]') ON CONFLICT DO NOTHING;
""" + "".join(f"INSERT INTO grants VALUES ('parity-{p}-{a.replace('.', '-').replace('_', '-')}','{p}','{a}','incident_workflow','incident-response','allow','active', '2026-01-01T00:00:00Z') ON CONFLICT DO NOTHING;\n" for p, a in GRANTS)
n = 0


def key(name=None):
    global n
    n += 1
    return {"Idempotency-Key": name or f"parity-incident-key-{n:04d}"}


def get(path, key=DEMO, **rest):
    return {"method": "GET", "path": path, "as": key, **rest}


def triage(alert, body, who=DEMO, headers=None, **rest):
    return {"method": "POST", "path": f"/v1/alerts/{alert}/triage/commands", "as": who, "body": body, "headers": key() if headers is None else headers, **rest}


CONTEXT = {"service": "checkout", "summary": "Errores 5xx en checkout ñ", "observed_at": "2026-12-31T10:00:00Z", "source": "grafana", "severity": "sev2"}
DECLARE = {"operation": "triage_declare", "expected_version": 1, "reason": "real", "severity": "sev2", "impact": "No se puede pagar", "alert_context": CONTEXT}
INC, RUN = "/v1/incidents/${declared.incident_id}", "${detail.runs.1.run_id}"


def command(name, version, who=DEMO, actor="demo-human", headers=None, **extra):
    status = extra.pop("status", None)
    body = {"command": name, "actor": "human", "actor_reference": {"reference_version": "1.0.0", "principal_id": actor}} | extra
    if version is not None:
        body["expected_incident_version"] = version
    return {"method": "POST", "path": f"{INC}/runs/{RUN}/commands", "as": who, "body": body, "headers": key() if headers is None else headers, **({"status": status} if status else {})}


def state(sql):
    return {"sql": sql}


HYP = '{"hypotheses":[{"hypothesis_id":"hyp_1","statement":"s","confidence":"high","status":"open","supporting_evidence":["ev_1"],"title":"Fallan los cobros","secret":"x"}],"evidence":[{"evidence_id":"ev_1","source":"grafana-mcp","summary":"5xx","other":1}]}'
MIT = '{"mitigation_strategy":{"mitigation_id":"mit_1","description":"Volver a 1.2","steps":["rollback"],"risk":"low","verification_check":"5xx < 1%","approval_status":"pending","execution_mode":"simulated"}}'
MOVE = "UPDATE incident.incidents SET state = state || '{}'::jsonb WHERE incident_id='${declared.incident_id}'; UPDATE incident.runs SET state = state || '{}'::jsonb WHERE run_id='${detail.runs.1.run_id}';"


def move(name, status="running", pending="null", extra="{}"):
    return state(f"UPDATE incident.incidents SET state = state || '{extra}'::jsonb || '{{\"state\":\"{name}\"}}'::jsonb WHERE incident_id='${{declared.incident_id}}';"
                 f"UPDATE incident.runs SET state = state || '{{\"current_state\":\"{name}\",\"status\":\"{status}\",\"pending_command\":{pending},\"terminated_reason\":null}}'::jsonb WHERE run_id='${{detail.runs.1.run_id}}';")


CONTENT = {"summary": "Cayó checkout", "impact": "Sin pagos", "timeline": [{"event_id": {"$": "events.events.0.event_id"}, "description": "inicio"}],
           "cause": {"statement": "versión mala", "certainty": "confirmed"}, "strategy": "rollback", "actions_taken": [], "verification": "5xx bajó", "pending": ["alerta"], "unknowns": []}
V = {"$": "now.version"}
NOW = {"method": "GET", "path": INC, "as": DEMO, "save": "now", "status": 200}
START = {"workflow_version": "1.0.0", "objective": "investigate"}


def start(body, who=DEMO, headers=None, **rest):
    return {"method": "POST", "path": f"{INC}/runs", "as": who, "body": body, "headers": key() if headers is None else headers, **rest}


STEPS = [
    get("/v1/incidents", status=200), get("/v1/incidents", key=LIMITED, status=403), get("/v1/incidents", key="", status=401),
    get("/v1/alerts/alert-one/triage", status=404), get("/v1/alerts/alert-one/triage/context", status=200), get("/v1/alerts/X/triage", status=400),
    get("/v1/alerts/alert-one/triage/context", key=AGENT, status=200), get("/v1/alerts/alert-one/triage", key=LIMITED, status=403),
    triage("alert-one", {"operation": "open_triage", "expected_version": 1}, status=200),
    triage("alert-one", {"operation": "open_triage", "expected_version": 1}, status=200, name="next version", headers=key("parity-open-triage-0001")),
    triage("alert-one", {"operation": "open_triage", "expected_version": 1}, headers=key("parity-open-triage-0001"), status=200, name="replay"),
    triage("alert-one", {"operation": "open_triage", "expected_version": 2}, headers=key("parity-open-triage-0001"), status=409, name="key conflict"),
    triage("alert-one", {"operation": "open_triage", "expected_version": 9}, status=409),
    triage("alert-one", {"operation": "nope", "expected_version": 1}, status=422), triage("alert-one", {"operation": "open_triage"}, status=400),
    triage("alert-one", {"operation": "open_triage", "expected_version": True}, status=400), triage("alert-one", b"{", status=400),
    triage("alert-one", {"operation": "open_triage", "expected_version": 1}, headers={}, status=400),
    triage("alert-one", {"operation": "open_triage", "expected_version": 1, "reason": "x"}, status=422),
    triage("alert-one", {"operation": "triage_dismiss", "expected_version": 2}, status=422),
    triage("alert-one", {"operation": "triage_declare", "expected_version": 2, "reason": "r", "severity": "sev9", "impact": "i", "alert_context": CONTEXT}, status=422),
    triage("alert-one", DECLARE | {"expected_version": 2, "alert_context": CONTEXT | {"observed_at": "ayer"}}, status=422),
    triage("alert-one", DECLARE | {"expected_version": 2, "impact": "  "}, status=422),
    triage("alert-two", {"operation": "triage_dismiss", "expected_version": 1, "reason": "ruido"}, who=AGENT, status=200, name="an agent dismisses"),
    triage("alert-two", {"operation": "triage_dismiss", "expected_version": 1, "reason": "ruido"}, status=409, name="terminal"),
    triage("alert-three", DECLARE, who=AGENT, status=403),
    triage("alert-one", DECLARE | {"expected_version": 2}, headers=key("parity-declare-000001"), status=201, save="declared"),
    {"wait": 1.0},
    triage("alert-one", DECLARE | {"expected_version": 2}, headers=key("parity-declare-000001"), status=201, name="declare replay"),
    {"wait": 0.5},
    triage("alert-one", DECLARE | {"expected_version": 3}, status=409, name="already declared"),
    triage("alert-four", DECLARE, who=ADMIN, status=201, name="declared without run.start", save="blocked"),
    {"wait": 0.5},
    get("/v1/incidents/${blocked.incident_id}/timeline", status=200),
    get("/v1/alerts/alert-one/triage", status=200), get("/v1/alerts/alert-one/triage/eligible-incidents", status=200),
    get(INC, status=200, save="detail"), get(INC, key=ADMIN, status=200), get(INC, key=LIMITED, status=403),
    get("/v1/incidents/inc-absent", status=404), get("/v1/incidents/X", status=422),
    get("/v1/incidents?status=open", status=200), get("/v1/incidents?status=closed", status=422), get("/v1/incidents?limit=1", status=200),
    get("/v1/incidents?limit=0", status=422), get("/v1/incidents?since=2020-01-01T00:00:00Z", status=200), get("/v1/incidents?since=2020-01-01", status=422),
    get(f"{INC}/timeline", status=200, save="events"), get(f"{INC}/timeline?limit=1", status=200), get(f"{INC}/timeline?after=seq:1", status=200),
    get(f"{INC}/timeline?after=nope", status=422), get(f"{INC}/timeline?after=seq:-2", status=422), get(f"{INC}/timeline?run_id=run_aaaaaaaa", status=404),
    get(f"{INC}/snapshot", status=200), get(f"{INC}/runs/{RUN}", status=200), get(f"{INC}/runs/{RUN}/events", status=200),
    get(f"{INC}/runs/run_aaaaaaaa", status=404), get(f"{INC}/runs/bad", status=422),
    get(f"{INC}/runs/{RUN}/context", status=200), get(f"{INC}/runs/{RUN}/context", key=ADMIN, status=403),
    start(START, status=201, headers=key("parity-start-0001"), name="human retry"),
    start(START, status=200, headers=key("parity-start-0001"), name="start replay"),
    start(START | {"objective": "mitigate"}, headers=key("parity-start-0001"), status=409), start(START | {"objective": "mitigate"}, status=409),
    start(START | {"objective": "dance"}, status=422), start(START | {"workflow_version": "2.0.0"}, status=422), start(START, headers={}, status=422),
    start(START | {"resume_from_run_id": RUN}, status=200), start(START | {"resume_from_run_id": "run_aaaaaaaa"}, status=404), start(START, who=ADMIN, status=403),
    # The investigator would write these; the case does, the same way on both databases.
    move("mitigating", "awaiting_human", '"approve_mitigation"', HYP[:-1] + "," + MIT[1:]),
    get("/v1/incidents", status=200), get(INC, status=200), get(f"{INC}/runs/{RUN}/context", status=200),
    NOW, command("approve_mitigation", None, status=422), command("approve_mitigation", 0, status=409), command("approve_mitigation", V, actor="admin-human", status=403),
    command("approve_mitigation", V, who=ADMIN, actor="admin-human", status=403), command("approve_mitigation", V, who=AGENT, actor="incident-harness", status=403),
    command("escalate", None, status=409), command("dance", V, status=422), command("cancel_run", V, status=422), command("cancel_run", None, status=409),
    command("propose_disposition", None, status=422), command("propose_disposition", None, disposition="dismiss", status=409),
    command("request_changes", V, comment="otra vez", status=202, headers=key("parity-command-0001")),
    command("request_changes", V, comment="otra vez", status=202, headers=key("parity-command-0001")),
    command("request_changes", V, comment="distinta", status=409, headers=key("parity-command-0001")),
    get(f"{INC}/runs/{RUN}", status=200),
    move("mitigating", "awaiting_human", '"approve_mitigation"', MIT),
    NOW, command("approve_mitigation", V, comment="ok", status=202, authorization={"action": "run.approve", "resource": {"type": "incident_workflow", "id": "incident-response"}}),
    command("approve_mitigation", V, authorization={"action": "run.command", "resource": {"type": "incident_workflow", "id": "incident-response"}}, status=422),
    command("verification_passed", V, status=409), NOW, command("verification_passed", V, status=202),
    {"wait": 1.0},
    start(START | {"objective": "postmortem"}, headers=key("parity-start-pm-01"), status=201, save="pm"), NOW,
    get(f"{INC}/postmortem", status=404),
    {"method": "PUT", "path": f"{INC}/postmortem", "as": DEMO, "body": {"expected_version": 0, "content": {}}, "status": 422},
    {"method": "PUT", "path": f"{INC}/postmortem", "as": DEMO, "body": {"expected_version": 0, "content": CONTENT | {"timeline": []}}, "status": 422},
    {"method": "PUT", "path": f"{INC}/postmortem", "as": DEMO, "body": {"expected_version": 0, "content": CONTENT | {"cause": {"statement": "x", "certainty": "sure"}}}, "status": 422},
    {"method": "PUT", "path": f"{INC}/postmortem", "as": DEMO, "body": {"expected_version": 0, "content": CONTENT | {"timeline": [{"event_id": "evt_absent", "description": "x"}]}}, "status": 422},
    {"method": "PUT", "path": f"{INC}/postmortem", "as": DEMO, "body": {"expected_version": 0, "content": CONTENT}, "status": 201},
    {"method": "PUT", "path": f"{INC}/postmortem", "as": DEMO, "body": {"expected_version": 0, "content": CONTENT}, "status": 409},
    {"method": "PUT", "path": f"{INC}/postmortem", "as": DEMO, "body": {"expected_version": 1, "content": CONTENT | {"pending": []}}, "status": 200},
    {"method": "POST", "path": f"{INC}/runs/${{pm.run_id}}/commands", "as": DEMO, "headers": key(), "status": 409, "name": "close without review",
     "body": {"command": "close_incident", "actor": "human", "actor_reference": {"reference_version": "1.0.0", "principal_id": "demo-human"}, "expected_incident_version": V, "authorization": {"action": "run.approve", "resource": {"type": "incident_workflow", "id": "incident-response"}}}},
    {"method": "POST", "path": f"{INC}/postmortem/reviews", "as": DEMO, "body": {"version": 1, "outcome": "approved"}, "status": 409},
    {"method": "POST", "path": f"{INC}/postmortem/reviews", "as": DEMO, "body": {"version": 2, "outcome": "maybe"}, "status": 422},
    {"method": "POST", "path": f"{INC}/postmortem/reviews", "as": AGENT, "body": {"version": 2, "outcome": "approved"}, "status": 403},
    {"method": "POST", "path": f"{INC}/postmortem/reviews", "as": DEMO, "body": {"version": 2, "outcome": "approved", "comment": "bien"}, "status": 201},
    get(f"{INC}/postmortem", status=200), get(f"{INC}/postmortem", key=ADMIN, status=200), get(f"{INC}/postmortem", key=LIMITED, status=403),
    {"method": "POST", "path": f"{INC}/runs/${{pm.run_id}}/commands", "as": DEMO, "headers": key(), "status": 202, "name": "close",
     "body": {"command": "close_incident", "actor": "human", "actor_reference": {"reference_version": "1.0.0", "principal_id": "demo-human", "display_name": "Demo"}, "expected_incident_version": V, "authorization": {"action": "run.approve", "resource": {"type": "incident_workflow", "id": "incident-response"}}}},
    get("/v1/action-catalog", status=200), get("/v1/incident-memory/changes", status=200), get("/v1/incident-memory/changes", key=ADMIN, status=403),
    get("/v1/incidents?status=open", status=200), get("/v1/incidents?status=recent", status=200), get(INC, status=200), get(f"{INC}/timeline", status=200),
    triage("alert-five", {"operation": "triage_link", "expected_version": 1, "reason": "igual", "target_incident_id": {"$": "declared.incident_id"}}, status=409),
    triage("alert-five", {"operation": "triage_link", "expected_version": 1, "reason": "igual", "target_incident_id": {"$": "blocked.incident_id"}}, status=200),
    triage("alert-six", {"operation": "triage_link", "expected_version": 1, "reason": "igual", "target_incident_id": "inc-absent"}, status=404),
]
