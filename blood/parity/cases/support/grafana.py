"""A local, deterministic MCP server for the parity cases, shared by both backends.

The query names the answer (`ANSWERS`). `initialize` fails in every way before it succeeds: each
backend's attempts are counted, as both make them in the same order. Every message is checked
against the exact contract; a wrong one gets a 418."""
import json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openrouter import Raw, dump

TOKEN = "parity-mcp-token"
SCHEMA = {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "sre-agent-gateway", "version": "1"}}


def text(payload):
    """A tool result whose text content is `payload` as JSON."""
    return {"result": {"content": [{"type": "text", "text": dump(payload)}]}}


def vector(result, kind="vector", **more):
    return text({"resultType": kind, "result": result} | more)


ROW = {"metric": {"job": "ñ"}, "value": [1789000000.5, "1"]}
ANSWERS = {
    "vector": vector([ROW]), "matrix": vector([ROW], "matrix"), "scalar": vector([1789000000, "1"], "scalar"), "string": vector([1.5, "x"], "string"),
    "bare sample": text({"result": [1789000000.5, "1"]}), "bare list": text({"result": []}), "null type": text({"result": [ROW], "resultType": None}),
    "nested": text({"status": "success", "data": {"resultType": "vector", "result": [ROW], "warnings": ["inner"]}}),
    "outer warnings": text({"warnings": ["outer"], "data": {"resultType": "vector", "result": [ROW], "warnings": ["inner"]}}),
    "data as result": text({"data": [ROW], "resultType": "vector"}), "nested data": text({"data": {"data": [ROW], "warnings": ["lost"]}}),
    "nan": vector([{"value": Raw("NaN"), "low": Raw("-Infinity"), "text": "NaN"}]), "nan sample": vector([Raw("NaN"), "1"], "scalar"),
    "sample as vector": vector([1, "1"]), "list as scalar": vector([ROW], "scalar"), "true sample": text({"result": [True, "1"]}), "unknown type": vector([], "table"),
    "number type": vector([], 5), "long value": vector([1, "x" * 257], "scalar"), "endless time": vector([Raw("1e999"), "x"], "scalar"), "mixed": vector([ROW, 5]), "no result": text({"other": 1}), "a list": text([1]),
    "1000": vector([{}] * 1000), "1001": vector([{}] * 1001), "warnings": vector([], warnings=["a"] * 16), "17 warnings": vector([], warnings=["a"] * 17),
    "long warning": vector([], warnings=["x" * 501]), "number warning": vector([], warnings=[1]), "null warnings": vector([], warnings=None),
    # The envelope.
    "structured": {"result": {"resultType": "vector", "result": [ROW]}}, "no envelope": Raw(dump({"resultType": "vector", "result": [ROW]})),
    "rpc error": {"error": {"code": -1, "message": "no"}}, "null error": {"error": None, "result": {}}, "tool error": {"result": {"isError": True, "content": []}},
    "not an error": {"result": {"isError": False, "content": [{"type": "text", "text": '{"result": []}'}]}}, "no content": {"result": {"content": []}},
    "content without text": {"result": {"content": [{"type": "image"}, {"type": "text", "text": "{}"}]}}, "odd content": {"result": {"content": [5, {"text": '{"result": []}'}]}},
    "text not json": {"result": {"content": [{"type": "text", "text": "up is 1"}]}}, "null result": {"result": None},
    "empty": Raw(""), "null": Raw("null"), "not json": Raw("<html>"), "stream": ("stream", vector([ROW])), "two events": ("events", vector([ROW])), "broken stream": Raw("data: {nope\n\n"),
    # Transport.
    "500": 500, "404": 404, "504": 504, "302": 302, "dropped": None, "slow": 31,
    # Documents.
    "documents": text({"total": 2, "documents": [{"a": 1.50}, {}], "warnings": ["w"]}), "hits": text({"hits": [{"b": 1}]}), "list": text([{"c": None}]), "no documents": text({}),
    "total only": text({"total": 9}), "float total": text({"total": 1.0, "documents": []}), "minus total": text({"total": -1}), "true total": text({"total": True}), "null total": text({"total": None}),
    "null documents": text({"documents": None, "hits": []}), "odd documents": text({"documents": [1]}), "100 documents": text([{}] * 100), "101 documents": text([{}] * 101), "a word": text("up"), "bad warnings": text({"warnings": "w"}),
}
STARTS = [500, {"error": {"code": 1}}, {"result": 5}, Raw("nope"), "refused notification", "ok"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, body=b"", **headers):
        self.send_response(status)
        for name, value in ({"Content-Length": str(len(body))} | {k.replace("_", "-"): v for k, v in headers.items()}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def give(self, made, message, **headers):
        if made is None:
            return self.connection.close()
        if isinstance(made, int):
            return self.answer(made)
        style, made = made if isinstance(made, tuple) else ("plain", made)
        body = made if isinstance(made, Raw) else dump({"jsonrpc": "2.0", "id": message["id"]} | made)
        if style == "stream":
            body = f"event: message\r\ndata: {body}\r\n\r\n"
        if style == "events":
            body = f": hello\nid: 1\ndata:{body}\n\ndata: {{}}\n\n"
        self.answer(200, body.encode(), Content_Type="application/json" if style == "plain" else "text/event-stream", **headers)

    def do_POST(self):
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        server, method, params = self.server, message.get("method"), message.get("params")
        session = self.headers.get("Mcp-Session-Id")
        right = self.headers.get("Authorization") == f"Bearer {TOKEN}" and self.headers.get("Accept") == "application/json, text/event-stream"
        right = right and self.headers.get_content_type() == "application/json" and message.get("jsonrpc") == "2.0" and ("id" in message) == (method != "notifications/initialized")
        with server.lock:
            if method == "initialize":
                start = server.outcomes[min(server.starts // 2, len(server.outcomes) - 1)]
                server.starts += 1
        if method == "initialize" and right and params == SCHEMA:
            if isinstance(start, str) and not isinstance(start, Raw):
                return self.give(("stream", {"result": SCHEMA | {"serverInfo": {}}}), message, Mcp_Session_Id="refused" if start != "ok" else "good")
            return self.give(start, message)
        if method == "notifications/initialized" and right and params == {} and session in ("refused", "good"):
            return self.answer(500 if session == "refused" else 202)
        if method != "tools/call" or not right or session != "good":
            print("unexpected MCP message", dict(self.headers), message, file=sys.stderr)
            return self.answer(418)
        arguments = params["arguments"]
        query = arguments.pop("expr", None) or arguments.pop("query")
        expected = ({"datasourceUid": "webstore-metrics", "queryType": "instant", "endTime": "now-5m"} if params["name"] == "query_prometheus" else
                    {"datasourceUid": "webstore-logs", "index": "otel-logs-*", "startTime": "now-90s", "endTime": "now", "limit": 100})
        if arguments != expected or set(params) != {"name", "arguments"}:
            return self.give(text({"documents": [arguments], "result": [arguments]}), message)
        made = ANSWERS.get(query, 404)
        if made == 31:
            time.sleep(made)
            made = vector([])
        self.give(made, message)


def start(outcomes=STARTS):
    """The endpoint of a server whose successive `initialize` calls end as `outcomes` say."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads, server.lock, server.starts, server.outcomes = True, threading.Lock(), 0, outcomes
    server.handle_error = lambda *_: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}/mcp"


OWNER = "INSERT INTO mcp_servers VALUES ('grafana-mcp', 'mcp-platform', '1.0.0', 'active', 'http://grafana-mcp:8000/mcp', 'Grafana MCP', 'private', 'Governed ñ.', '[\"grafana\", \"mcp\"]', '2025-01-01', '2025-01-01');\n" + "".join(
    f"INSERT INTO mcp_tools VALUES ('{tool}', 'grafana-mcp', 'mcp-platform', '1.0.0', 'active', '{tool}', '{name}', 'private', 'Reads.', '[\"grafana\"]', '2025-01-01', '2025-01-01');\n"
    for tool, name in (("query_prometheus", "Query Prometheus"), ("query_elasticsearch", "Query Elasticsearch"))) + "".join(
    f"INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description) VALUES ('{kind}', '{name}', 'active', 'mcp-platform', 'mcp', '{name}', 'x', 'private', 'x');\n"
    f"INSERT INTO grants (grant_id, principal_id, action, resource_type, resource_id, effect, status, created_at) VALUES ('grant-{name.replace('_', '-')}', 'demo-human', '{action}', '{kind}', '{name}', 'allow', 'active', '2025-01-01');\n"
    for kind, name, action in (("mcp_server", "grafana-mcp", "mcp.discovery"), ("mcp_tool", "query_prometheus", "mcp.invoke"), ("mcp_tool", "query_elasticsearch", "mcp.invoke")))


def metrics(key, expr, status=200, **rest):
    body = {"datasource_uid": "webstore-metrics", "expr": expr, "query_type": "instant", "end_time": "now-5m"} | rest.pop("change", {})
    return {"method": "POST", "path": "/v1/mcp/tools/query_prometheus", "as": key, "body": body, "status": status, "name": expr[:40], **rest}


def logs(key, query, status=200, **rest):
    body = {"datasource_uid": "webstore-logs", "index": "otel-logs-*", "query": query, "start_time": "now-90s", "end_time": "now", "limit": 100} | rest.pop("change", {})
    return {"method": "POST", "path": "/v1/mcp/tools/query_elasticsearch", "as": key, "body": body, "status": status, "name": query[:40], **rest}
