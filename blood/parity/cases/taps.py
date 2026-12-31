"""Decisions tapped in a linked chat, carried out by the API's own worker.

The taps are queued as the chat gateway queues them. Every outcome, what the chat is told and what
the incident became are compared through the rows both backends leave.
"""
import importlib.util, os, threading

spec = importlib.util.spec_from_file_location("taps_base", os.path.join(os.path.dirname(__file__), "investigator.py"))
base = importlib.util.module_from_spec(spec)
base.ENV, base.psql = ENV, psql
spec.loader.exec_module(base)


class Upstream(base.Upstream):
    def do_POST(self):
        # The executor fails the first operation it is asked for.
        if self.path.startswith("/v1/operations/") and not getattr(self.server, "failed", False):
            self.server.failed = True
            self.rfile.read(int(self.headers["Content-Length"]))
            return self.answer(500, {"error": {"code": "execution_failed", "message": "x"}})
        super().do_POST()


SERVERS = {}
for kind in ("python", "blood"):
    SERVERS[kind] = base.http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    SERVERS[kind].service = ""
    threading.Thread(target=SERVERS[kind].serve_forever, daemon=True).start()


def SETTINGS_FOR(kind):
    url = f"http://127.0.0.1:{SERVERS[kind].server_port}"
    return base.SETTINGS_FOR(kind) | {"INVESTIGATOR_GATEWAY_URL": url, "DEPLOY_EXECUTOR_URL": url, "CHAT_TAPS_WORKER": "on"}


SETUP_SQL = base.SETUP_SQL + """
INSERT INTO incident.chat_link_codes (code_sha256, created_at, expires_at, principal_id) VALUES (repeat('a', 64), now(), now() + interval '1 hour', 'demo-human');
INSERT INTO incident.chat_links (chat_id, code_sha256, linked_at, principal_id, telegram_user_id) VALUES (77, repeat('a', 64), now(), 'demo-human', 77);
"""


def tap(name, command="approve_mitigation", who="demo-human", signs=None, version="(payload->>'incident_version')::int", body=None):
    """Queues a tap on the newest decision message and gives the worker time to carry it out."""
    sent = body or f"""jsonb_build_object('command', '{command}', 'actor', 'human', 'expected_incident_version', {version},
        'actor_reference', jsonb_build_object('reference_version', '1.0.0', 'principal_id', '{signs or who}', 'display_name', 'Ana'))"""
    return [{"sql": f"""INSERT INTO incident.chat_taps (idempotency_key, chat_id, decision_message_id, principal_id, incident_id, run_id, body)
        SELECT 'telegram-{name}', chat_id, message_id, '{who}', payload->>'incident_id', payload->>'run_id', {sent}
        FROM incident.chat_outbox WHERE kind = 'mitigation_decision' ORDER BY message_id DESC LIMIT 1"""}, {"wait": 1.5}]


def outcomes(**expected):
    """Fails the case when a tap did not end as expected."""
    checks = " ".join(f"""IF NOT EXISTS (SELECT 1 FROM incident.chat_taps WHERE idempotency_key = 'telegram-{k}' AND status_code = {status} AND error_code IS NOT DISTINCT FROM {f"'{code}'" if code else 'NULL'})
        THEN RAISE EXCEPTION 'tap {k}: %', (SELECT row_to_json(t) FROM (SELECT status_code, error_code, attempts FROM incident.chat_taps WHERE idempotency_key = 'telegram-{k}') t); END IF;""" for k, (status, code) in expected.items())
    return {"sql": f"DO $$ BEGIN {checks} END $$"}


STEPS = [
    *base.incident("roll"),
    *tap("nobody", who="nobody"), *tap("ungranted", who="admin-human"), *tap("other", signs="admin-human"), *tap("empty", body="'{}'::jsonb"),
    *tap("wrong", version="0"), *tap("failed"),
    outcomes(nobody=(401, "authentication_failed"), ungranted=(403, "not_authorized"), other=(403, "actor_attribution_mismatch"), empty=(422, "validation_error"), failed=(409, "execution_failed")),
    {"sql": "UPDATE incident.incidents SET version = version + 1"}, *tap("stale"), outcomes(stale=(409, "incident_changed")),
    base.get(base.ROLL), *tap("approved"), outcomes(approved=(202, None)),
    base.get(base.ROLL, until=base.failures(1), save="roll_now"), *tap("rejected", command="reject_mitigation"), outcomes(rejected=(202, None)),
    base.get(base.ROLL), base.get(f"{base.ROLL}/timeline?limit=200"),
]
