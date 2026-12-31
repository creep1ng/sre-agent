"""Without a provider key or an MCP endpoint, their routes do not exist; the evidence routes do."""
KEY = ENV["ADMIN_HUMAN_API_KEY"]
STEPS = [
    {"method": "POST", "path": "/v1/responses", "as": KEY, "body": {"model": "triage-agent", "input": "x"}, "status": 404},
    {"method": "GET", "path": "/v1/mcp/discovery", "as": KEY, "status": 404},
    {"method": "POST", "path": "/v1/mcp/tools/query_prometheus", "as": KEY, "body": {}, "status": 404},
    {"method": "GET", "path": "/v1/usage/consumption?month=2025-01", "as": KEY, "status": 200},
    {"method": "GET", "path": "/v1/audit-events?decision=allow", "as": KEY, "status": 200},
]
