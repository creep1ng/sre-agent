"""The agent's investigations against a scripted gateway and deploy-executor.

The alert's service names the script: what the model answers, and how the tools behave. Both
backends talk to the same stand-ins, and every prompt they send is compared through the stored
run context.
"""
import http.server, json, os, sys, threading, uuid

sys.path.insert(0, os.path.dirname(__file__))
DEMO, ADMIN, AGENT = ENV["DEMO_HUMAN_API_KEY"], ENV["ADMIN_HUMAN_API_KEY"], ENV["INCIDENT_HARNESS_API_KEY"]
PROM = {"result_type": "vector", "result": [{"metric": {"service": "x"}, "value": [1, "0.4"]}], "warnings": []}
EMPTY = {"result_type": "vector", "result": [], "warnings": []}
LOGS = {"total": 2, "documents": [{"_source": {"@timestamp": "2026-12-31T10:00:00Z", "resource": {"service.name": "s", "host": "h"}, "severity": {"text": "ERROR"}, "body": "falló ñ", "attributes": {"a": 1, "data_stream": {}}, "traceId": "t"}}] * 2, "warnings": ["w"]}
TOOL = {"action": "use_tool", "tool": "query_prometheus", "arguments": {"expr": "up", "end_time": "now", "datasource_uid": "ds"}}
LOG_TOOL = {"action": "use_tool", "tool": "query_elasticsearch", "arguments": {"query": "service.name:checkout-api AND x", "start_time": "a", "end_time": "b"}}


def hypothesis(state, title="Fallan los cobros"):
    ids = [e["evidence_id"] for e in state["collected_evidence"]]
    return {"action": "propose_hypothesis", "title": title, "statement": "**Causa:** versión mala", "confidence": "high", "supporting_evidence": ids[-1:],
            "verdicts": {ids[-1]: {"verdict": "supports", "finding": "errores"}} if ids else {}}


def mitigation(state, **extra):
    return {"action": "propose_mitigation", "description": "Volver a la anterior", "steps": ["rollback"], "risk": "low", "verification_check": "5xx < 1%",
            "based_on_hypothesis": state["incident"]["hypotheses"][-1]["hypothesis_id"], **extra}


def rollback(tag):
    return {"operation": {"service": "roll", "operation": "deployment.rollback", "parameters": {"to_tag": tag}}}


def model(state, text):
    service, calls = state["incident"]["alert"]["service"], len(state["tool_calls"])
    known, rejected = state["incident"]["hypotheses"], "previous reply was rejected" in text
    if state["objective"] == "verify":
        if not calls:
            return TOOL
        return {"action": "verify_mitigation", "passed": False, "summary": "sigue fallando", "supporting_evidence": [state["collected_evidence"][-1]["evidence_id"]]}
    match service:
        case "loop" | "roll":
            if not state["collected_evidence"] and not known:
                return LOG_TOOL if calls == 0 else TOOL
            if not known:
                return hypothesis(state)
            if service == "loop":
                return mitigation(state)
            return mitigation(state, **rollback("1.2" if rejected or state.get("refused_mitigations") else "9.9"))
        case "empty":
            return TOOL if not calls else {"action": "conclude", "summary": "nada", "supporting_evidence": []} if rejected else hypothesis(state)
        case "garbage":
            return "no soy json"
        case "badfields":
            return {"action": "propose_hypothesis", "statement": "", "confidence": "sure", "supporting_evidence": ["x"], "zzz": 1}
        case "unknown":
            return {"action": "conclude", "summary": "x", "supporting_evidence": ["ev_none"]}
        case "steps":
            return TOOL
        case "human":
            return "```json\n" + json.dumps({"action": "request_human", "reason": "hace falta una persona"}) + "\n```"
        case "changes":
            return {"action": "use_tool", "tool": "midnight_recent_changes", "arguments": {"service": "changes"}} if not calls else hypothesis(state) if not known else {"action": "request_human", "reason": "listo"}
        case "notool":
            return {"action": "use_tool", "tool": "rm", "arguments": {}}
        case "last":
            return TOOL if calls < 5 else hypothesis(state, title="una\ndos")
    return TOOL


class Upstream(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def answer(self, status, body, **headers):
        data = json.dumps(body).encode()
        self.send_response(status)
        for name, value in ({"Content-Type": "application/json", "Content-Length": str(len(data))} | {k.replace("_", "-"): v for k, v in headers.items()}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        rid = str(uuid.uuid4())
        if self.path == "/v1/mcp/discovery":
            schema = {"type": "object", "properties": {"expr": {"type": "string"}}}
            return self.answer(200, {"request_id": rid, "tools": [{"resource_type": "mcp_tool", "tool_id": t, "action": "mcp.invoke", "input_schema": schema} for t in ("query_prometheus", "query_elasticsearch")]})
        if self.path.startswith("/v1/changes"):
            one = {"change_id": "c", "kind": "deploy", "status": "succeeded", "version": "1.3", "commit_sha": None, "author": "ñ", "url": None, "occurred_at": "2026-12-31T09:00:00Z"}
            return self.answer(200, {"changes": [one], "request_id": rid})
        if self.path == "/v1/services/roll":
            return self.answer(200, {"service": "roll", "container": {"image": "reg/roll:1.3"}, "available_tags": ["1.2", "1.3"], "flags": {},
                                     "operations": [{"operation": "deployment.rollback", "parameters": ["to_tag"], "risk": {"level": "low"}}]})
        if self.path == "/v1/catalog":
            return self.answer(200, {"services": [{"service": "roll", "flags": {}, "operations": [{"operation": "deployment.rollback", "parameters": ["to_tag"]}]}]})
        self.answer(404, {"error": {"code": "service_not_enrolled", "message": "x"}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        rid = str(uuid.uuid4())
        if self.path == "/v1/responses":
            text = body["input"]
            if "Objective: postmortem" in text:
                reply = {"what_happened": "Cayó  loop", "probable_cause": "Versión mala", "what_we_did": "Volver", "how_we_verified": "Bajó"}
            else:
                state = json.JSONDecoder().raw_decode(text[text.rindex("\nState: ") + 8:])[0]
                service = state["incident"]["alert"]["service"]
                if service == "denied":
                    return self.answer(403, {"error": {"code": "resource_unavailable"}, "request_id": rid})
                if service == "down":
                    return self.answer(503, {"error": {"code": "upstream_unavailable"}, "request_id": rid})
                self.server.service = service
                reply = model(state, text)
            out = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
            return self.answer(200, {"id": "resp_1", "status": "completed", "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": out}]}], "request_id": rid})
        if self.path.startswith("/v1/operations/"):
            signed = all(self.headers.get(h) for h in ("x-executor-timestamp", "x-executor-signature", "idempotency-key"))
            return self.answer(200 if signed else 401, {"execution_id": "exec_1", "outcome": "rolled_back", "replayed": False, "before": {"image": "roll:1.3"}, "after": {"image": "roll:1.2"}, "executed_at": "2026-12-31T10:00:00+00:00", "duration_ms": 5})
        service = self.server.service
        if service == "toolfail":
            return self.answer(502, {"error": {"code": "upstream_unavailable"}, "request_id": rid})
        if service == "toolbad":
            return self.answer(502, {"error": {"code": "upstream_invalid"}, "request_id": rid})
        if service == "tool422":
            return self.answer(422, {"error": {"code": "contract_validation_failed"}, "request_id": rid})
        if service == "toolshape":
            return self.answer(200, {"surprise": 1}, X_Request_ID=rid)
        self.answer(200, LOGS if self.path.endswith("elasticsearch") else EMPTY if service == "empty" else PROM, X_Request_ID=rid)


# One server per backend, so one's script never sees the other's service.
SERVERS = {}
for kind in ("python", "blood"):
    SERVERS[kind] = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    SERVERS[kind].service = ""
    threading.Thread(target=SERVERS[kind].serve_forever, daemon=True).start()


def SETTINGS_FOR(kind):
    url = f"http://127.0.0.1:{SERVERS[kind].server_port}"
    return {"INVESTIGATOR_GATEWAY_URL": url, "INVESTIGATOR_GATEWAY_API_KEY": AGENT, "INVESTIGATOR_MODEL_ALIAS": "triage-agent", "VERIFICATION_DELAY_SECONDS": "0.2",
            "POSTMORTEM_DRAFT": "agent", "DEPLOY_EXECUTOR_URL": url, "INVESTIGATOR_OUTPUT_LANGUAGE": "es"}


ACTIONS = ["run.start", "run.read", "run.command", "run.approve", "run.read_context", "alert.read", "incident.declare"]
SETUP_SQL = """
INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags)
VALUES ('incident_workflow','incident-response','active','incident-owner','incident_workflow','incident-response','Workflow','private','', '[]') ON CONFLICT DO NOTHING;
INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags)
VALUES ('service_operation','roll:deployment.rollback','active','deploy-executor','deploy_executor','roll:deployment.rollback','Rollback','private','', '[]');
INSERT INTO grants VALUES ('parity-exec','incident-harness','mitigation.execute','service_operation','roll:deployment.rollback','allow','active','2026-01-01T00:00:00Z');
""" + "".join(f"INSERT INTO grants VALUES ('parity-{a.replace('.', '-').replace('_', '-')}','demo-human','{a}','incident_workflow','incident-response','allow','active','2026-01-01T00:00:00Z') ON CONFLICT DO NOTHING;\n" for a in ACTIONS)


def settled(answer):
    return answer["runs"] and all(r["status"] != "running" for r in answer["runs"][1:]) and len(answer["runs"]) > 1


def get(path, **rest):
    return {"method": "GET", "path": path, "as": DEMO, "status": 200, **rest}


def incident(service):
    context = {"service": service, "summary": f"Errores en {service}", "observed_at": "2026-12-31T10:00:00Z", "source": "grafana", "severity": "sev2"}
    path = f"/v1/incidents/${{{service}.incident_id}}"
    return [{"method": "POST", "path": f"/v1/alerts/alert-{service}/triage/commands", "as": DEMO, "headers": {"Idempotency-Key": f"parity-investigate-{service}"}, "save": service, "status": 201,
             "body": {"operation": "triage_declare", "expected_version": 1, "reason": "real", "severity": "sev2", "impact": "No se puede pagar", "alert_context": context}},
            get(path, until=settled, save=f"{service}_now"), get(f"{path}/timeline"), get(f"{path}/runs/${{{service}_now.runs.1.run_id}}/context")]


def command(service, name, run=1, status=202):
    return {"method": "POST", "path": f"/v1/incidents/${{{service}.incident_id}}/runs/${{{service}_now.runs.{run}.run_id}}/commands", "as": DEMO, "status": status,
            "headers": {"Idempotency-Key": f"parity-{service}-{name}-{run}"},
            "body": {"command": name, "actor": "human", "actor_reference": {"reference_version": "1.0.0", "principal_id": "demo-human"}, "expected_incident_version": {"$": f"{service}_now.version"}}}


def failures(n):
    """The incident after its n-th failed verification and the investigation that follows."""
    return lambda a: len(a["runs"]) >= n + 2 and a["runs"][n + 1]["status"] == "awaiting_human"


ROLL = "/v1/incidents/${roll.incident_id}"
STEPS = [s for name in ("empty", "garbage", "badfields", "unknown", "steps", "human", "changes", "notool", "last", "denied", "down", "toolfail", "toolbad", "tool422", "toolshape", "loop") for s in incident(name)] + [
    command("loop", "approve_mitigation"), get("/v1/incidents/${loop.incident_id}", save="loop_now"), command("loop", "verification_passed"),
    get("/v1/incidents/${loop.incident_id}/postmortem", status=None, until=lambda a: "version" in a), get("/v1/incidents/${loop.incident_id}/timeline?limit=200"),
    get("/v1/action-catalog"), *incident("roll"), command("roll", "approve_mitigation"),
    get(ROLL, until=failures(1), save="roll_now"), command("roll", "approve_mitigation", run=2),
    get(ROLL, until=failures(2), save="roll_now"), command("roll", "approve_mitigation", run=3),
    get(ROLL, until=lambda a: a["state"] == "investigating", save="roll_now"), {"wait": 0.5}, get(ROLL), get("/v1/action-catalog"), {"method": "GET", "path": "/v1/action-catalog", "status": 401}, get(f"{ROLL}/timeline?limit=200"),
    get(f"{ROLL}/runs/${{roll_now.runs.3.run_id}}/context"),
]
