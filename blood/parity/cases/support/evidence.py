"""Audit rows written straight into both databases, to read evidence no request would leave."""
import hashlib, hmac, json

COMPLETE = {"availability": "complete", "source": "openrouter", "input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "billed_usd": "0.0010",
            "currency": "USD", "precision": "exact", "pricing_context": {"observed_at": "2025-03-01T00:00:00Z", "price_version": "openrouter:v1"}}
NONE = {k: None for k in COMPLETE} | {"source": "openrouter"}
ABSENT, UNAVAILABLE = NONE | {"availability": "absent"}, NONE | {"availability": "unavailable"}
PARTIAL = NONE | {"availability": "partial", "input_tokens": 4}


def uid(n, kind=0):
    return f"{kind:08d}-0000-4000-8000-{n:012d}"


def ref(key, domain, value):
    return {"algorithm": "hmac-sha-256", "key_version": 1, "digest": hmac.new(key.encode(), f"sre-audit-v1\0{domain}\0{value}".encode(), hashlib.sha256).hexdigest()}


REF = {"algorithm": "hmac-sha-256", "key_version": 1, "digest": "a" * 64}
SUBJECT = {"identity": {"principal_ref": REF, "principal_kind": "agent", "principal_status": "active", "credential_ref": REF, "authenticated_at": "2025-01-01T00:00:00Z"},
           "resource": {"resource_type": "llm_model", "resource_ref": REF}, "model_alias_ref": REF,
           "policy_decision": {"decision": "allow", "reason_code": "grant_matched", "policy_ref": None, "grant_ref": REF}}
NOBODY = dict.fromkeys(SUBJECT)


def event(n, at, request, consumption=None, stage="response", incident=None, run=None, event_id=None, status=200, operation="responses.create", subject=None):
    """One `INSERT` for a stored event; `incident` and `run` are references."""
    text = lambda v: "'" + json.dumps(v).replace("'", "''") + "'"
    subject = subject or (NOBODY if stage in ("validation", "authentication", "audit") else SUBJECT)
    correlation = {"request_id": request, "incident_ref": incident, "run_ref": run, "task_ref": None, "trace_ref": None}
    redaction = {"policy_version": "redaction-1.0.0", "result": "success", "source_class": "none", "categories": [], "match_count": 0, "sink_eligible": False, "tool_schema_version": None}
    return (f"INSERT INTO audit_events (event_id, occurred_at, operation, action, stage, outcome, response_status, retryable, latency_ms, correlation, identity, resource, model_alias_ref, policy_decision, consumption, redaction, content_state, authoritative_acceptance, ordinary_result, exporter_result) "
            f"VALUES ('{event_id or uid(n, 9)}', '{at}', '{operation}', 'invoke', '{stage}', '{'success' if status < 400 else 'error'}', {status}, false, 1, {text(correlation)}, {', '.join(text(subject[k]) for k in SUBJECT)}, {text(consumption)}, {text(redaction)}, 'absent', 'accepted', 'released', 'not_attempted');\n")


def attribution(request, event_id, credited=True):
    credit = "'acme/m-1-20260901', 'acme'" if credited else "NULL, 'acme'"
    return f"INSERT INTO request_attributions VALUES ('{request}', '{event_id}', 'triage-agent', 'acme/m-1', 'acme', 'openrouter', {credit}, '2025-03-01');\n"
