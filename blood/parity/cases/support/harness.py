"""What these cases add to the harness, and helpers for their steps."""
import sys

harness = sys.modules["__main__"]

ROUTE = "UPDATE resources SET concrete_model = '{}', inference_provider = '{}' WHERE resource_id = 'triage-agent'"
NO_AUDIT = "ALTER TABLE audit_events ADD CONSTRAINT parity_no_audit CHECK (false) NOT VALID"
AUDIT_AGAIN = "ALTER TABLE audit_events DROP CONSTRAINT parity_no_audit"


def route(model="acme/m-1", provider="acme"):
    return {"sql": ROUTE.format(model, provider)}


def ask(key, prompt, status=200, **rest):
    ids = rest.pop("ids", {})
    return {"method": "POST", "path": "/v1/responses", "as": key, "body": {"model": "triage-agent", "input": prompt} | ids,
            "status": status, "name": prompt[:40], **rest}


def get(key, path, status=200, **rest):
    return {"method": "GET", "path": path, "as": key, "status": status, **rest}


def incident(name):
    return f"INSERT INTO incident.incidents VALUES ('{name}', '{{}}', 0, now(), now());"


def wait_longer():
    """The harness gives up on an answer after 30 s; a case about a 30 s bound needs more."""
    client = harness.http.client

    class Patient(client.HTTPConnection):
        def __init__(self, *args, timeout=60, **rest):
            super().__init__(*args, timeout=max(timeout, 60), **rest)

    client.HTTPConnection = Patient
