"""GET /v1/usage/consumption and /v1/usage/requests: selectors, coverage, exact sums and refusals."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "support"))
import evidence as ev
import openrouter
from harness import AUDIT_AGAIN, NO_AUDIT, ROUTE, ask, get

ADMIN, DEMO, AGENT = ENV["ADMIN_HUMAN_API_KEY"], ENV["DEMO_HUMAN_API_KEY"], ENV["INCIDENT_HARNESS_API_KEY"]
SETTINGS = openrouter.settings(OPENROUTER_TIMEOUT_SECONDS="10")
C, uid = ev.COMPLETE, ev.uid
R = lambda domain, value: ev.ref(ENV["AUDIT_HMAC_KEY"], domain, value)
A, B, RUN1, RUN2 = R("incident_id", "inc_a"), R("incident_id", "inc_b"), R("run_id", "run_1"), R("run_id", "run_2")
SETUP_SQL = ROUTE.format("acme/m-1", "acme") + ";\n" + "".join([
    # January: every request complete, one price version, amounts of different scales.
    ev.event(1, "2025-01-05", uid(1), C, incident=A, run=RUN1), ev.event(2, "2025-01-06", uid(2), C | {"billed_usd": "2"}, incident=A, run=RUN2),
    ev.event(3, "2025-01-07", uid(3), C | {"billed_usd": "0.000000000000000000000000000000000000000000001"}, incident=A, run=RUN1),
    ev.event(4, "2025-01-31T23:59:59.999999Z", uid(4), C | {"input_tokens": 9223372036854775807, "output_tokens": 0, "total_tokens": 9223372036854775807}),
    # February: a request that began in January does not count here; two versions, so no amount.
    ev.event(5, "2025-02-01", uid(4), C), ev.event(6, "2025-02-01", uid(6), C),
    ev.event(7, "2025-02-02", uid(7), C | {"pricing_context": {"observed_at": "2025-02-01T00:00:00Z", "price_version": "openrouter:v2"}}),
    # March: mixed coverage. April: only unknown. May: a request whose events disagree.
    ev.event(8, "2025-03-01", uid(8), C), ev.event(9, "2025-03-02", uid(9), ev.PARTIAL), ev.event(10, "2025-03-03", uid(10), ev.ABSENT, stage="upstream", status=503),
    ev.event(11, "2025-04-01", uid(11), None, stage="validation", status=422), ev.event(12, "2025-04-02", uid(12), ev.UNAVAILABLE, stage="upstream", status=502),
    ev.event(13, "2025-05-01", uid(13), C, incident=A, run=RUN1), ev.event(14, "2025-05-02", uid(13), C, incident=B, run=RUN2), ev.event(15, "2025-05-03", uid(15), C),
    ev.event(16, "2025-05-04", uid(16), C, incident=B, run=RUN2), ev.event(17, "2025-05-05", uid(16), C, incident=B, run=RUN2),
    # June: malformed evidence. July: attribution not linked to an answer. August: linked to one.
    ev.event(18, "2025-06-01", uid(18), {"availability": "complete"}), ev.event(19, "2025-07-01", uid(19), C, stage="routing"), ev.attribution(uid(19), uid(19, 9)),
    ev.event(20, "2025-08-01", uid(20), C), ev.attribution(uid(20), uid(20, 9)), ev.event(21, "2025-08-02", uid(21), C), ev.attribution(uid(21), uid(21, 9), credited=False),
    # September: consumption that breaks its own rules. October: a request id that is not one.
    ev.event(22, "2025-09-01", uid(22), C | {"billed_usd": "01"}), ev.event(23, "2025-10-01", "not-a-uuid", C),
    # Year 1, and exactly 1000 and 1001 events.
    ev.event(24, "0001-01-02", uid(24), C),
    *[ev.event(n, "2024-01-01", uid(n), C) for n in range(2000, 3000)], *[ev.event(n, "2024-02-01", uid(n), C) for n in range(3000, 4001)],
])
NOW = f"{datetime.now(timezone.utc):%Y-%m}"
READS = ("consumption", "requests")


def reads(query, status=200, both=None, key=ADMIN, **rest):
    return [get(key, f"/v1/usage/{kind}{query}", s, name=query, **rest) for kind, s in zip(READS, both or (status, status))]


STEPS = [
    *[step for n in range(1, 6) for step in reads(f"?month=2025-0{n}")],
    *reads("?month=2025-06", both=(503, 503)), *reads("?month=2025-07", both=(200, 503)), *reads("?month=2025-08"),
    *reads("?month=2025-09", both=(200, 503)), *reads("?month=2025-10", both=(200, 503)), *reads("?month=2025-12"),
    *reads("?month=2024-01"), *reads("?month=2024-02", 413), *reads("?month=9999-11"), get(ADMIN, "/v1/usage/consumption?month=0002-01"),
    *reads("?incident_id=inc_a"), *reads("?incident_id=inc_b"), *reads("?incident_id=nobody"), *reads("?incident_id=" + "x" * 128),
    *reads(f"?request_id={uid(13)}"), *reads(f"?request_id={uid(8)}"), *reads(f"?request_id={uid(12)}"), *reads(f"?request_id={uid(11)}"),
    *reads("?request_id=" + uid(8).replace("-", "")), *reads(f"?request_id=urn:uuid:{uid(8)}"), *reads("?request_id=%7B" + uid(8) + "%7D"),
    *[step for bad in ("", "?", "?month=", "?month=2025-13", "?month=9999-12", "?month=0000-01", "?month=2025-1", "?request_id=x", "?request_id=", "?incident_id=",
                       "?incident_id=" + "x" * 129, "?month=2025-01&month=2025-02", "?month=2025-01&incident_id=inc_a", "?month=2025-01&page=2", "?from=2025-01-01", "?other=1")
      for step in reads(bad, 422)],
    *reads("?month=2025-01", both=(200, 422), body=b"{}"),
    *reads("?month=2025-01", 401, key=""), *reads("?month=2025-01", 403, key=DEMO), *reads("?month=2025-13", 422, key=""),
    ask(AGENT, "plain", ids={"incident_id": "inc_live", "run_id": "run_live"}, save="one"), ask(AGENT, "tokens only", ids={"incident_id": "inc_live"}),
    ask(AGENT, "400", 502, ids={"incident_id": "inc_live"}), ask(AGENT, "408", 504), ask("", "plain", 401), ask(ADMIN, "plain", 403),
    *reads("?incident_id=inc_live"), *reads("?request_id=${one.request_id}"), *reads(f"?month={NOW}"),
    {"sql": "ALTER TABLE request_attributions RENAME TO parity_attributions"}, *reads("?month=2025-12", both=(200, 503)),
    {"sql": "ALTER TABLE parity_attributions RENAME TO request_attributions"},
    {"sql": "ALTER TABLE grants RENAME TO parity_grants"}, *reads("?month=2025-01", 503), {"sql": "ALTER TABLE parity_grants RENAME TO grants"},
    {"sql": NO_AUDIT}, *reads("?month=2025-01", 503), {"sql": AUDIT_AGAIN},
]
