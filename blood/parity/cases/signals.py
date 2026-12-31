"""Alert intake from Grafana, the live alerts, change events and the decision taken on each."""
ADMIN, DEMO, LIMITED = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"], ENV["RESTRICTED_HARNESS_API_KEY"]
SECRET = ENV["ALERT_INTAKE_GRAFANA_SECRET"]
SETTINGS = {"ALERT_INTAKE_PRINCIPAL_ID": "demo-human"}
ACTIONS = ["run.start", "run.read", "alert.read", "alert.associate", "incident.declare", "change.read", "change.write"]
SETUP_SQL = """
INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags)
VALUES ('incident_workflow','incident-response','active','incident-owner','incident_workflow','incident-response','Workflow','private','', '[]') ON CONFLICT DO NOTHING;
""" + "".join(f"INSERT INTO grants VALUES ('parity-{a.replace('.', '-')}','demo-human','{a}','incident_workflow','incident-response','allow','active','2026-01-01T00:00:00Z') ON CONFLICT DO NOTHING;\n" for a in ACTIONS)


def alert(n, status="firing", **labels):
    return {"fingerprint": f"fp{n}", "status": status, "startsAt": "2026-12-31T10:00:00.123456789Z", "endsAt": "2026-12-31T11:00:00Z" if status == "resolved" else "0001-01-01T00:00:00Z",
            "labels": {"alertname": "HighErrors", "service_name": f"svc {n}", "severity": "critical"} | labels, "annotations": {"summary": "Errores ñ", "description": " muchos "}}


def send(body, secret=SECRET, status=200, **rest):
    return {"method": "POST", "path": "/v1/alert-intake/grafana", "as": secret, "body": body, "status": status, **rest}


def change(body, status, who=DEMO):
    return {"method": "POST", "path": "/v1/changes", "as": who, "body": body, "status": status}


def get(path, status=200, who=DEMO):
    return {"method": "GET", "path": path, "as": who, "status": status}


C = {"source": "github-actions", "external_id": "run-1", "service": "checkout", "kind": "deploy", "version": "1.3", "commit_sha": "abcdef1", "url": "https://x/1", "occurred_at": "2026-12-31T09:00:00+02:00"}
STEPS = [
    get("/v1/alerts"), get("/v1/alerts", 403, LIMITED), get("/v1/alerts", 401, ""),
    send({"alerts": []}, secret="nope", status=401), send(b"{", status=422), send({"alerts": 1}, status=422), send({"alerts": [{}] * 101}, status=413),
    send({"alerts": [alert(1, big="x" * 1025)]}, status=413), send({"alerts": []}),
    send({"groupKey": "g", "alerts": [alert(1)]}), {"wait": 1}, send({"groupKey": "g", "alerts": [alert(1)]}, name="redelivery"), {"wait": 0.5},
    send({"alerts": [alert(2, service_name="svc 1", severity="Warning")]}, name="joins the open incident"), {"wait": 0.3},
    send({"alerts": [alert(3, severity="weird", num=5, b=True, z=None), {"fingerprint": "", "status": "firing"}, "x", alert(4, status="odd")]}), {"wait": 0.7},
    send({"alerts": [alert(1, status="resolved")]}), send({"alerts": [alert(1)]}, name="a resolved episode stays resolved"),
    send({"alerts": [alert(5, status="resolved") | {"annotations": {}, "labels": {}}]}),
    get("/v1/alerts"), {"method": "GET", "path": "/v1/incidents", "as": DEMO, "status": 200},
    change(C, 201), change(C, 200), change(C | {"occurred_at": None}, 200), change({k: v for k, v in C.items() if k != "occurred_at"}, 200), change(C | {"version": "9"}, 409),
    change(C | {"kind": "ci", "status": "failed", "external_id": " run-2 ", "service": "pay", "occurred_at": "2026-12-31T08:30:00Z"}, 201), change(C, 403, LIMITED),
    change({}, 422), change([], 422), change(b"{", 422), change(C | {"kind": "x", "status": "y", "extra": 1}, 422), change(C | {"service": "Checkout", "external_id": ""}, 422),
    change(C | {"commit_sha": "XYZ", "url": "ftp://x", "version": 3}, 422), change(C | {"occurred_at": "2099-01-01T00:00:00Z"}, 422), change(C | {"occurred_at": "2026-01-01T00:00:00"}, 422),
    change(C | {"occurred_at": "ayer"}, 422), change(C | {"external_id": "x" * 201}, 422),
    get("/v1/changes"), get("/v1/changes?service=checkout&limit=1"), get("/v1/changes?since=2026-12-31T08:00:00Z"), get("/v1/changes?until=2026-01-01T00:00:00Z"),
    get("/v1/changes?limit=0", 422), get("/v1/changes?limit=101", 422), get("/v1/changes?limit=x", 422), get("/v1/changes?nope=1", 422), get("/v1/changes?service=X", 422), get("/v1/changes", 403, LIMITED),
    get("/v1/event-decisions"), get("/v1/event-decisions?decision=interrupt&limit=2"), get("/v1/event-decisions?decision=never", 422), get("/v1/event-decisions?since=2026-12-31T00:00:00Z&until=2026-12-30T00:00:00Z", 422),
    get("/v1/event-decisions?limit=201", 422), get("/v1/event-decisions", 403, LIMITED),
]
