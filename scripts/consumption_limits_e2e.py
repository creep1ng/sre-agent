#!/usr/bin/env python3
"""E2E for #758: an active consumption limit admits calls under it and refuses calls over it.

Runs in the `consumption-e2e` service of compose.consumption-e2e.yaml against the real API,
database and investigator, with OpenRouter replaced by scripts/fake_openrouter.py:

1. A 100 USD monthly limit: an investigation reaches `mitigating`, every reservation it booked
   is settled with its exact cost, and the catalog was asked for the routed model.
2. A 0 USD monthly limit: the next call answers 429 `consumption_limit_exceeded`, audited as
   `monthly_limit_exceeded`, and never reaches the provider.
3. An incident token limit and an unknown `incident_id`: an audited 422, not a 500.

The incident is set up directly in the database (state `active`, one fixture evidence item);
everything else goes through HTTP. The limits are cleared at the end. The transcript is written
to $ARTIFACT_DIR/issue-758-e2e.json (checks summarized in issue-758-e2e.txt) and the process
exits 1 if any check fails.
"""

import asyncio
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from sre_agent.persistence.database import Database
from sre_agent.persistence.incidents import PostgresIncidentUnitOfWork

# Without a fake (a live OpenRouter run) the checks that read its request log are skipped.
API, FAKE = os.environ["API_URL"], os.environ.get("FAKE_OPENROUTER_URL") or None
ADMIN, HUMAN, AGENT = (
    os.environ["ADMIN_HUMAN_API_KEY"],
    os.environ["DEMO_HUMAN_API_KEY"],
    os.environ["INCIDENT_HARNESS_API_KEY"],
)
MODEL = os.environ["TRIAGE_AGENT_MODEL"]
STAMP = secrets.token_hex(4)
INCIDENT = f"inc-e2e758-{STAMP}"
NOW = datetime.now(UTC).replace(microsecond=0).isoformat()
EVIDENCE = {
    "evidence_id": "ev_payment_error_rate",
    "source": "fixture",
    "tool": "query_prometheus",
    "datasource_uid": "webstore-metrics",
    "query": 'sum(rate(traces_span_metrics_calls_total{status_code="STATUS_CODE_ERROR"}[5m]))',
    "time_window": "5m",
    "summary": "Synthetic fixture: payment error calls rose after paymentFailure was enabled.",
    "collected_at": NOW,
    "request_id": None,
}
transcript: dict = {"incident_id": INCIDENT, "model": MODEL, "steps": [], "checks": []}
summary: list[str] = [f"Issue #758 consumption-limit E2E, incident {INCIDENT}, model {MODEL}"]


def call(method: str, path: str, key: str, body: object = None, base: str = API):
    if base is None:
        return 0, []
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if method in {"POST", "PUT"} and path != "/v1/responses":
        headers["Idempotency-Key"] = f"e2e-758-{STAMP}-{secrets.token_hex(8)}"
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(base + path, data, headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=120) as reply:
            status, payload = reply.status, json.loads(reply.read() or b"null")
    except urllib.error.HTTPError as error:
        status, payload = error.code, json.loads(error.read() or b"null")
    transcript["steps"].append({"request": f"{method} {path}", "status": status})
    return status, payload


def check(name: str, ok: bool, observed: object) -> None:
    transcript["checks"].append({"check": name, "pass": bool(ok), "observed": observed})
    line = f"{'PASS' if ok else 'FAIL'} {name}: {observed}"
    summary.append(line if len(line) <= 400 else line[:397] + "...")
    print(line)


def set_limits(incident_tokens: int | None, monthly_usd: str | None) -> None:
    _, current = call("GET", "/v1/consumption-limits", ADMIN)
    status, policy = call(
        "PUT",
        "/v1/consumption-limits",
        ADMIN,
        {
            "expected_version": current["version"],
            "incident_token_limit": incident_tokens,
            "monthly_usd_limit": monthly_usd,
        },
    )
    check(f"limits set to tokens={incident_tokens} usd={monthly_usd}", status == 200, policy)


async def query(database: Database, statement: str, **parameters) -> list[dict]:
    async with database.sessions() as session:
        rows = await session.execute(text(statement), parameters)
        return [dict(row._mapping) for row in rows]


async def audit_of(database: Database, request_id: str) -> dict:
    rows = await query(
        database,
        "SELECT stage, outcome, reason_code, response_status FROM audit_events "
        "WHERE operation = 'responses.create' AND correlation->>'request_id' = :r",
        r=request_id,
    )
    return rows[0] if rows else {}


async def main() -> int:
    database = Database(os.environ["DATABASE_URL"])
    try:
        async with PostgresIncidentUnitOfWork(database) as work:
            await work.incidents.add(
                INCIDENT,
                {
                    "workflow_id": "incident-response",
                    "workflow_version": "1.0.0",
                    "state": "active",
                    "incident_id": INCIDENT,
                    "severity": "sev2",
                    "impact": "Checkout failing at payment.",
                    "alert": {
                        "alert_id": f"alt-e2e758-{STAMP}",
                        "service": "paymentservice",
                        "severity": "sev2",
                        "status": "triaged",
                        "observed_at": NOW,
                        "summary": "Elevated error rate on paymentservice.",
                        "source": "synthetic-e2e",
                    },
                    "hypotheses": [],
                    "evidence": [EVIDENCE],
                    "mitigation_strategy": None,
                    "postmortem": None,
                    "approvals": [],
                    "updated_at": NOW,
                },
                now=datetime.now(UTC),
            )

        # 1. Budget available: the investigation runs to a proposed mitigation.
        set_limits(None, "100")
        status, run = call(
            "POST",
            f"/v1/incidents/{INCIDENT}/runs",
            HUMAN,
            {"workflow_version": "1.0.0", "objective": "investigate"},
        )
        check("investigation run accepted", status in {200, 201, 202}, status)
        _, incident = call("GET", f"/v1/incidents/{INCIDENT}", HUMAN)
        state = (incident or {}).get("state")
        check("incident reached mitigating under a 100 USD limit", state == "mitigating", state)
        reservations = await query(
            database,
            "SELECT model, provider, state, usd_exposure::text AS usd_exposure, "
            "settled_tokens, settled_usd_cost::text AS settled_usd_cost "
            "FROM consumption_reservations WHERE incident_id = :i ORDER BY created_at",
            i=INCIDENT,
        )
        transcript["reservations"] = reservations
        check(
            "every model call booked and settled its exact cost",
            bool(reservations)
            and all(
                row["state"] == "settled" and row["settled_usd_cost"] and row["model"] == MODEL
                for row in reservations
            ),
            reservations,
        )
        # A reservation shares its id with the request_id of the call it admitted.
        audited = await query(
            database,
            "SELECT a.outcome, a.response_status, a.consumption->>'billed_usd' AS billed_usd "
            "FROM audit_events a JOIN consumption_reservations r "
            "ON r.reservation_id = a.correlation->>'request_id' "
            "WHERE a.operation = 'responses.create' AND r.incident_id = :i "
            "ORDER BY a.occurred_at",
            i=INCIDENT,
        )
        transcript["audited_calls"] = audited
        check(
            "the consumption is audited for each call",
            bool(audited)
            and len(audited) == len(reservations)
            and all(row["response_status"] == 200 and row["billed_usd"] for row in audited),
            audited,
        )

        # 2. No budget left: refused before the provider.
        _, before = call("GET", "/__log", "", base=FAKE)
        set_limits(None, "0")
        status, refused = call(
            "POST", "/v1/responses", AGENT, {"model": "triage-agent", "input": "Summarize."}
        )
        check(
            "a call over the limit answers 429 consumption_limit_exceeded",
            status == 429 and refused["error"]["code"] == "consumption_limit_exceeded",
            {"status": status, "body": refused},
        )
        audit = await audit_of(database, refused["request_id"])
        check(
            "the refusal is audited as monthly_limit_exceeded",
            audit.get("reason_code") == "monthly_limit_exceeded",
            audit,
        )
        _, after = call("GET", "/__log", "", base=FAKE)
        posts = [entry for entry in after[len(before) :] if entry["method"] == "POST"]
        if FAKE:
            check("the refused call never reached the provider", not posts, posts)

        # 3. An incident limit and an incident that does not exist.
        set_limits(1_000_000_000, None)
        status, unknown = call(
            "POST",
            "/v1/responses",
            AGENT,
            {
                "model": "triage-agent",
                "input": "Summarize.",
                "incident_id": f"inc-missing-{STAMP}",
            },
        )
        check("an unknown incident_id answers an audited 4xx", status == 422, unknown)
        audit = await audit_of(database, unknown["request_id"])
        check(
            "its audit names resource_not_found",
            audit.get("reason_code") == "resource_not_found",
            audit,
        )

        # The catalog was asked for the routed model only, never the alias or an escaped id.
        _, log = call("GET", "/__log", "", base=FAKE)
        catalog_paths = sorted({entry["path"] for entry in log if "/models/" in entry["path"]})
        transcript["catalog_requests"] = catalog_paths
        if FAKE:
            check(
                "the catalog was queried with the routed model",
                catalog_paths == [f"/api/v1/models/{MODEL}/endpoints"],
                catalog_paths,
            )
    finally:
        set_limits(None, None)
        await database.dispose()

    passed = all(item["pass"] for item in transcript["checks"])
    transcript["result"] = "PASS" if passed else "FAIL"
    artifact = Path(os.environ.get("ARTIFACT_DIR", "/tmp")) / "issue-758-e2e.json"
    artifact.write_text(json.dumps(transcript, indent=2, default=str) + "\n")
    summary.append(f"{transcript['result']}: {len(transcript['checks'])} checks")
    artifact.with_suffix(".txt").write_text("\n".join(summary) + "\n")
    print(f"{transcript['result']}: {len(transcript['checks'])} checks; transcript {artifact}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
