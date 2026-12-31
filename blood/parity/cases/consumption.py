"""Consumption limits of POST /v1/responses: the catalog's bounds, exact money, reservations and refusals.

The answer's text repeats the `max_output_tokens` the provider got, so a wrong ceiling shows."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "support"))
import evidence as ev
import openrouter
from harness import ROUTE, ask, incident, route

AGENT = ENV["INCIDENT_HARNESS_API_KEY"]
SETTINGS = openrouter.settings(OPENROUTER_MANAGEMENT_API_KEY=openrouter.MANAGEMENT, OPENROUTER_TIMEOUT_SECONDS="10")
SETUP_SQL = ROUTE.format("acme/m-1", "acme") + ";" + incident("inc_a") + incident("inc_b")
A, B = {"incident_id": "inc_a"}, {"incident_id": "inc_b"}


def limits(tokens="NULL", usd="NULL", version=1, clear=True):
    return {"sql": (f"DELETE FROM consumption_reservations;" if clear else "") + f"UPDATE consumption_limit_policies SET incident_token_limit = {tokens}, monthly_usd_limit = {usd}, version = {version}"}


REFUSED = {"tiny-window": 429, "no-limits": 429, "no-pricing": 429, "null-pricing": 429, "dear": 429, "dear-output": 429, "one-unknown": 429, "negative": 429,
           "word-price": 429, "number-price": 429, "nan-price": 429, "only-long-scale": 500, "overflow": 503, "far-exponent": 429, "long-price": 429, "zero-tokens": 429, "float-tokens": 429,
           "true-tokens": 429, "over-64-bits": 429, "vast": 503, "blank-provider": 429, "number-tag": 429, "elsewhere": 429, "empty": 429, "odd-entry": 429,
           "other-id": 429, "no-data": 429, "broken": 429, "failing": 429, "absent": 429}
# Without a dollar limit no price is needed.
UNPRICED = ("no-pricing", "one-unknown", "dear", "only-long-scale", "worst", "null-pricing", "vast")

STEPS = [
    limits(usd="1", version=2),
    *[step for slug in [*openrouter.CATALOGS, "absent"] for step in (route(f"acme/{slug}"), ask(AGENT, f"plain|{slug}", REFUSED.get(slug, 200)))],
    limits(tokens="500000", version=3),
    *[step for slug in UNPRICED for step in (route(f"acme/{slug}"), ask(AGENT, f"plain|{slug}", 429 if slug == "null-pricing" else 503 if slug == "vast" else 200))],
    limits(tokens="9223372036854775807"), route("acme/overflow"), ask(AGENT, "plain", 500, name="exposure over 64 bits"),
    route("acme/m-1", "ACME"), limits(usd="1"), ask(AGENT, "plain", 503, name="provider matches the catalog but not its own rule"),
    route("acme/worst", "acme/us"), ask(AGENT, "plain", 503, name="one endpoint by its tag"), route(),
    # The month: what was settled, what is still held, and what only the audit knows.
    limits(usd="0"), ask(AGENT, "plain", 429), limits(usd="0.0001"), ask(AGENT, "plain"), ask(AGENT, "plain", ids=A), ask(AGENT, "400", 502), ask(AGENT, "tokens only"),
    ask(AGENT, "plain", 429, name="held by a request of unknown cost"), 
    limits(), {"sql": ev.event(1, "now()", ev.uid(1), ev.COMPLETE | {"billed_usd": "0.6"}) .replace("'now()'", "now()") + ev.event(2, "2025-01-01", ev.uid(2), ev.COMPLETE | {"billed_usd": "90"})},
    limits(usd="0.61"), ask(AGENT, "plain", name="after audited spending"), limits(usd="0.6"), ask(AGENT, "plain", 429),
    # The incident.
    limits(tokens="9000", version=7), ask(AGENT, "plain", ids=A), ask(AGENT, "tokens only", ids=A), ask(AGENT, "408", 504, ids=A), ask(AGENT, "plain", 429, ids=A), ask(AGENT, "plain", ids=B),
    ask(AGENT, "plain", 422, ids={"incident_id": "inc_unknown"}), ask(AGENT, "plain", name="no incident named"),
    limits(tokens="69"), ask(AGENT, "plain", 429, ids=A), limits(tokens="70"), ask(AGENT, "plain", ids=A), limits(tokens="0", clear=False), ask(AGENT, "plain", 429, ids=A),
    # Both, and which one a refusal names.
    limits(tokens="69", usd="5"), ask(AGENT, "plain", 429, ids=A), limits(tokens="69", usd="0"), ask(AGENT, "plain", 429, ids=A),
    limits(tokens="100000", usd="0.6"), ask(AGENT, "plain", 429, ids=A), limits(tokens="100000", usd="5"), ask(AGENT, "plain", ids=A), ask(AGENT, "ñ" * 1000, ids=B),
    limits(tokens="1000", usd="0"), ask(AGENT, "plain", 429, name="no incident, no money"),
    # Costs that would change every later balance: the audit keeps them after the reservations go.
    limits(usd="1"), ask(AGENT, "huge cost"), ask(AGENT, "longest cost"), ask(AGENT, "408", 504), ask(AGENT, "no usage"),
    ask(AGENT, "503 charged", 503), ask(AGENT, "503 once"), ask(AGENT, "fallback", 502), limits(usd="0.000123456789", clear=False), ask(AGENT, "plain", 429),
    limits(), ask(AGENT, "plain", ids={"incident_id": "inc_unknown"}, name="no limit, no reservation"),
]
