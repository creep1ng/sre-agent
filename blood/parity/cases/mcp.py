"""GET /v1/mcp/discovery and POST /v1/mcp/tools/{tool_id}: session, inputs, results, refusals and audit."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "support"))
import grafana
from grafana import logs, metrics
from harness import AUDIT_AGAIN, NO_AUDIT, get

DEMO, ADMIN, AGENT = ENV["DEMO_HUMAN_API_KEY"], ENV["ADMIN_HUMAN_API_KEY"], ENV["INCIDENT_HARNESS_API_KEY"]
SETTINGS = {"GRAFANA_MCP_ENDPOINT": grafana.start(), "GRAFANA_MCP_TOKEN": grafana.TOKEN}
SETUP_SQL = grafana.OWNER
FOUND = "/v1/mcp/discovery"
names = list(grafana.ANSWERS)
METRICS, LOGS = names[:names.index("documents")], names[names.index("documents"):]
GOOD = {"vector", "matrix", "scalar", "string", "bare sample", "bare list", "null type", "nested", "outer warnings", "data as result", "nested data", "nan", "1000", "warnings", "structured",
        "no envelope", "not an error", "odd content", "stream", "two events", "documents", "hits", "list", "no documents", "total only", "100 documents"}
UNREACHED = {"500", "404", "504", "302", "dropped"}


def status(name):
    return 200 if name in GOOD else 503 if name in UNREACHED else 502


def sql(text):
    return {"sql": text}


def owner(table, change, back, *steps):
    return [sql(f"UPDATE {table} SET {change}"), *steps, sql(f"UPDATE {table} SET {back}")]


TOOL = "mcp_tools SET {} WHERE tool_id = 'query_prometheus'"
STEPS = [
    get(DEMO, FOUND), get(DEMO, FOUND + "?"), get(DEMO, FOUND + "?a=1", 422), get("", FOUND, 401), get(ADMIN, FOUND, 403), get("", FOUND + "?a=1", 422),
    # The session starts on the sixth try, and stays.
    *[metrics(DEMO, "vector", s) for s in (503, 502, 502, 502, 503, 200)],
    *[metrics(DEMO, name, status(name)) for name in METRICS if name != "slow"], *[logs(DEMO, name, status(name)) for name in LOGS],
    logs(DEMO, "a list", 502), metrics(DEMO, "documents", 502),
    *[metrics(DEMO, "vector", 422, change=change) for change in ({"extra": 1}, {"datasource_uid": "other"}, {"query_type": "range"}, {"end_time": "now-0m"}, {"end_time": "now-5"}, {"end_time": "now-"},
                                                                 {"end_time": "2026"}, {"expr": ""}, {"expr": 5}, {"expr": "x" * 4097}, {"expr": None}, {"end_time": "now-5M"})],
    metrics(DEMO, "vector", change={"end_time": "now"}), metrics(DEMO, "ñ" * 4096, 503), metrics(DEMO, "vector", change={"end_time": "now-10d"}),
    *[logs(DEMO, "hits", 422, change=change) for change in ({"limit": 0}, {"limit": 101}, {"limit": 5.0}, {"limit": True}, {"limit": "5"}, {"limit": None}, {"index": "*"}, {"start_time": "now"}, {"end_time": "now-1m"}, {"query": ""}, {"datasource_uid": "webstore-metrics"})],
    logs(DEMO, "hits", change={"limit": 1, "start_time": "now-1h"}),
    metrics(DEMO, "vector", 422, path="/v1/mcp/tools/other_tool"), metrics(DEMO, "vector", path="/v1/mcp/tools/query%5Fprometheus"), metrics(DEMO, "vector", 422, path="/v1/mcp/tools/query_elasticsearch"), metrics(DEMO, "vector", 422, body=b"{no"), metrics(DEMO, "vector", 422, body=[]),
    metrics(DEMO, "vector", 422, body=None), metrics(DEMO, "vector", headers={"Content-Type": "text/plain"}), metrics("", "vector", 401), metrics(ADMIN, "vector", 403), logs(AGENT, "hits", 403), metrics("", "", 422),
    # What a caller may see, and what the owner has switched off.
    sql("UPDATE grants SET status = 'revoked' WHERE grant_id = 'grant-query-elasticsearch'"), get(DEMO, FOUND), logs(DEMO, "hits", 403), sql("UPDATE grants SET status = 'active' WHERE grant_id = 'grant-query-elasticsearch'"),
    *owner("mcp_tools", "status = 'inactive' WHERE tool_id = 'query_prometheus'", "status = 'active'", get(DEMO, FOUND), metrics(DEMO, "vector", 403)),
    *owner("mcp_tools", "owner_id = 'someone' WHERE tool_id = 'query_prometheus'", "owner_id = 'mcp-platform'", get(DEMO, FOUND), metrics(DEMO, "vector", 403)),
    *owner("mcp_tools", "upstream_name = 'other' WHERE tool_id = 'query_prometheus'", "upstream_name = tool_id", get(DEMO, FOUND), metrics(DEMO, "vector", 403)),
    *owner("mcp_tools", "tags = '[\"NO\"]' WHERE tool_id = 'query_prometheus'", "tags = '[\"grafana\"]'", get(DEMO, FOUND, 403), metrics(DEMO, "vector", 403), logs(DEMO, "hits")),
    *owner("mcp_servers", "status = 'registered'", "status = 'active'", get(DEMO, FOUND, 403), metrics(DEMO, "vector", 403)),
    *owner("mcp_servers", "tags = '{}'", "tags = '[]'", get(DEMO, FOUND, 403), metrics(DEMO, "vector", 403)), get(DEMO, FOUND),
    *owner("principals", "status = 'inactive' WHERE principal_id = 'demo-human'", "status = 'active'", get(DEMO, FOUND, 401), metrics(DEMO, "vector", 401)),
    *[step for table in ("credentials", "grants") for step in (sql(f"ALTER TABLE {table} RENAME TO parity_{table}"), get(DEMO, FOUND, 500), metrics(DEMO, "vector", 500), sql(f"ALTER TABLE parity_{table} RENAME TO {table}"))],
    sql(NO_AUDIT), get(DEMO, FOUND, 503), metrics(DEMO, "vector", 503), metrics(DEMO, "500", 503), get(DEMO, FOUND + "?a", 503), get("", FOUND, 401), sql(AUDIT_AGAIN),
    metrics(DEMO, "vector"),
]
