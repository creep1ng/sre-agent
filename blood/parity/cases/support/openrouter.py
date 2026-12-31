"""A local, deterministic OpenRouter for the parity cases, shared by both backends.

The prompt's text names the answer (`ANSWERS`). An answer may depend on how often its prompt came,
counted modulo the calls one backend makes, so both backends see the same sequence. Every request
is checked against the exact contract; a wrong one gets a 418 that the case would show.
`GET /api/v1/models/{model}/endpoints` answers `CATALOGS[slug]`, or 404.
"""
import json, sys, threading, time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

KEY, MANAGEMENT = "parity-inference-key", "parity-management-key"
MODEL, PROVIDER = "acme/m-1", "acme"


def usage(tokens_in=11, tokens_out=7, cost="0.0000012300", **more):
    return {"input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out, "cost": Raw(cost)} | more


class Raw(str):
    """Text written into the JSON as it is, to send a number with its exact digits or a NaN."""


def dump(value):
    marks = []
    def mark(v):
        if isinstance(v, Raw):
            marks.append(v)
            return f"@raw{len(marks) - 1}@"
        if isinstance(v, dict):
            return {k: mark(x) for k, x in v.items()}
        return [mark(x) for x in v] if isinstance(v, list) else v
    text = json.dumps(mark(value))
    for i, raw in enumerate(marks):
        text = text.replace(f'"@raw{i}@"', raw)
    return text


def metadata(model, selected=1, attempts=None, attempt=1, provider="Acme", picked=None, **more):
    picked = picked or model
    out = {"requested": model, "strategy": "direct", "attempt": attempt,
           "endpoints": {"available": [{"provider": "Other", "model": "other/x", "selected": False}]
                         + [{"provider": provider, "model": picked, "selected": True}] * selected}}
    if attempts is not None:
        out["attempts"] = [{"provider": p, "model": picked, "status": s} for p, s in attempts]
    return out | more


def reply(body, text=None, **changes):
    model = body["model"]
    text = f"cap={body.get('max_output_tokens')}" if text is None else text
    message = {"type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": text}]}
    out = {"id": "gen-parity-0001", "model": model, "status": "completed", "created_at": 1789000000, "output": [message],
           "usage": usage(), "openrouter_metadata": metadata(model)} | changes
    return 200, {k: v for k, v in out.items() if v is not ...}


def error(status, headers=None, **more):
    return status, {"error": {"message": "no", "code": status}} | more, headers or {}


def message(**changes):
    return {"type": "message", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "x"}]} | changes


U503 = lambda b, n: error(503, {"Retry-After": "7"})
ANSWERS = {
    "plain": lambda b, n: reply(b),
    "two texts": lambda b, n: reply(b, output=[{"type": "reasoning"}, message(), message(content=[{"type": "other"}, {"type": "output_text", "text": "ñ 😀\n\"q\""}])]),
    # Evidence of routing.
    "retried inside": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], selected=2, attempt=2, attempts=[("acme", 503), ("ACME", 200)])),
    "fallback": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], attempt=2, attempts=[("other", 503), ("acme", 200)])),
    "early success": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], attempt=2, attempts=[("acme", 200), ("acme", 200)])),
    "wrong count": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], attempt=3, attempts=[("acme", 200)])),
    "no attempts": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], attempts=[])),
    "two selected": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], selected=2)),
    "none selected": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], selected=0)),
    "other provider": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], provider="other")),
    "other strategy": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], strategy="auto")),
    "no metadata": lambda b, n: reply(b, openrouter_metadata=...),
    "dated model": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], picked=b["model"] + "-20260901")),
    "unknown model": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], picked="acme/else")),
    "bad model name": lambda b, n: reply(b, openrouter_metadata=metadata(b["model"], picked="no slash")),
    # An answer that is not one.
    "bad id": lambda b, n: reply(b, id="resp-1"), "short id": lambda b, n: reply(b, id="gen-1234567"),
    "model drift": lambda b, n: reply(b, model="acme/else"), "body error": lambda b, n: reply(b, error={"code": 1}),
    "null error": lambda b, n: reply(b, error=None, incomplete_details=None),
    "incomplete": lambda b, n: reply(b, incomplete_details={"reason": "max"}), "not completed": lambda b, n: reply(b, status="failed"),
    "no output": lambda b, n: reply(b, output=[message(status="in_progress"), message(role="user")]),
    "empty text": lambda b, n: reply(b, text=""), "long text": lambda b, n: reply(b, text="x" * 65_537),
    "not an object": lambda b, n: (200, [1]), "not json": lambda b, n: (200, Raw("{nope")), "no body": lambda b, n: (200, Raw("")),
    # Consumption.
    "no usage": lambda b, n: reply(b, usage=...), "empty usage": lambda b, n: reply(b, usage={}), "odd usage": lambda b, n: reply(b, usage=[1]),
    "unknown usage": lambda b, n: reply(b, usage={"other": 1}), "tokens only": lambda b, n: reply(b, usage={"prompt_tokens": 3, "completion_tokens": 0, "total_tokens": 3}),
    "two names agree": lambda b, n: reply(b, usage=usage(prompt_tokens=11)), "two names differ": lambda b, n: reply(b, usage=usage(prompt_tokens=12)),
    "wrong total": lambda b, n: reply(b, usage=usage() | {"total_tokens": 99}), "float tokens": lambda b, n: reply(b, usage=usage() | {"input_tokens": Raw("11.0")}),
    "negative tokens": lambda b, n: reply(b, usage=usage() | {"input_tokens": -1}), "true tokens": lambda b, n: reply(b, usage=usage() | {"input_tokens": True}),
    "free": lambda b, n: reply(b, usage=usage(cost="0")), "zero scale": lambda b, n: reply(b, usage=usage(cost="0.000")),
    "exponent cost": lambda b, n: reply(b, usage=usage(cost="1.25E-7")), "big exponent": lambda b, n: reply(b, usage=usage(cost="2e2")),
    "huge cost": lambda b, n: reply(b, usage=usage(cost="1e30")),
    "text cost": lambda b, n: reply(b, usage=usage() | {"cost": "0.50"}), "nan cost": lambda b, n: reply(b, usage=usage(cost="NaN")),
    "negative cost": lambda b, n: reply(b, usage=usage(cost="-0.1")), "long cost": lambda b, n: reply(b, usage=usage(cost="0." + "1" * 63)),
    "longest cost": lambda b, n: reply(b, usage=usage(cost="0." + "1" * 62)), "null cost": lambda b, n: reply(b, usage=usage() | {"cost": None}),
    "no created_at": lambda b, n: reply(b, created_at=...), "text created_at": lambda b, n: reply(b, created_at="2026-09-01 10:00:00.5-05:00"),
    "naive created_at": lambda b, n: reply(b, created_at="2026-09-01T10:00:00"), "float created_at": lambda b, n: reply(b, created_at=Raw("1789000000.5")),
    # Failures, with and without usage and Retry-After.
    "408": lambda b, n: error(408), "504": lambda b, n: error(504, {"Retry-After": "12"}), "429": lambda b, n: error(429, {"Retry-After": "0030"}),
    "500": lambda b, n: error(500, {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}), "529": lambda b, n: error(529, {"Retry-After": "1000000"}),
    "502 with usage": lambda b, n: error(502, usage=usage(), created_at=1789000000), "404 routing": lambda b, n: error(404),
    "404 bare": lambda b, n: (404, {}), "400": lambda b, n: error(400, {"Retry-After": "5"}, usage=usage(), created_at=1789000000), "302": lambda b, n: (302, {}, {"Location": "/"}),
    "dropped": lambda b, n: None,
    # One retry of a fast, free 503. `n` counts this backend's calls.
    "503 once": lambda b, n: reply(b, text=f"attempt {n % 2 + 1}") if n % 2 else error(503), "503 twice": U503,
    "503 charged": lambda b, n: error(503, {"Retry-After": "7"}, usage=usage(), created_at=1789000000),
    "503 free usage": lambda b, n: reply(b, text="after free") if n % 2 else error(503, usage=usage(0, 0, "0"), created_at=1789000000),
    "503 then 500": lambda b, n: error(500) if n % 2 else error(503),
    "slow": lambda b, n: time.sleep(3) or reply(b), "503 then slow": lambda b, n: (time.sleep(1.5) or reply(b)) if n % 2 else error(503),
    "late 503": lambda b, n: time.sleep(5.2) or error(503, {"Retry-After": "7"}),
}


def endpoint(model, tag=PROVIDER, name="Acme", canonical=None, prompt="0.0000001", completion="0.0000002", **more):
    out = {"name": f"{name} | {canonical or model}", "model_id": model, "provider_name": name, "tag": tag, "context_length": 200_000,
           "max_prompt_tokens": None, "max_completion_tokens": 8_192, "pricing": {"prompt": prompt, "completion": completion}} | more
    return {k: v for k, v in out.items() if v is not ...}


# The endpoints of `acme/<slug>`, by slug.
CATALOGS = {
    "m-1": lambda m: [endpoint(m, canonical=m + "-20260901"), endpoint(m, name="Other", tag="other", prompt="9")],
    "m:free": lambda m: [endpoint(m)],
    "worst": lambda m: [endpoint(m, max_prompt_tokens=60), endpoint(m, tag="acme/us", name="Else", prompt="0.0001", completion="0.00001", context_length=500, max_completion_tokens=None)],
    "one-unknown": lambda m: [endpoint(m), endpoint(m, tag="acme/us", pricing={"prompt": "0.1"})],
    "no-window": lambda m: [endpoint(m, context_length=None, max_prompt_tokens=100), endpoint(m, tag="acme/eu", context_length=90, max_prompt_tokens=70)],
    "small-prompt": lambda m: [endpoint(m, max_prompt_tokens=10)], "small-window": lambda m: [endpoint(m, context_length=83)],
    "tiny-window": lambda m: [endpoint(m, context_length=81)],
    "no-limits": lambda m: [endpoint(m, context_length=None, max_completion_tokens=None)], "no-pricing": lambda m: [endpoint(m, pricing=...)],
    "null-pricing": lambda m: [endpoint(m, pricing=None)], "free": lambda m: [endpoint(m, prompt="0", completion="0")],
    "fee": lambda m: [endpoint(m, pricing={"prompt": "1e-7", "completion": "2E-7", "request": "0.9999"})],
    "null-fee": lambda m: [endpoint(m, pricing={"prompt": "1e-7", "completion": "2E-7", "request": None})],
    "dear": lambda m: [endpoint(m, prompt="0.1")], "dear-output": lambda m: [endpoint(m, completion="3")],
    "negative": lambda m: [endpoint(m, prompt="-1")], "minus-zero": lambda m: [endpoint(m, prompt="-0")], "word-price": lambda m: [endpoint(m, prompt="abc")],
    "number-price": lambda m: [endpoint(m, prompt=1)], "nan-price": lambda m: [endpoint(m, prompt="NaN")],
    "long-scale": lambda m: [endpoint(m, completion="0." + "0" * 36 + "1")], "scale-36": lambda m: [endpoint(m, completion="0." + "0" * 35 + "1")],
    "precise": lambda m: [endpoint(m, prompt="0.00000003333333333333333333333333", completion="0.0000012345678901234567890123456789")],
    "only-long-scale": lambda m: [endpoint(m, prompt="0", completion="0." + "0" * 36 + "1")],
    "overflow": lambda m: [endpoint(m, prompt="0", completion="0", context_length=None, max_prompt_tokens=2**63 - 1, max_completion_tokens=2**63 - 1)],
    "far-exponent": lambda m: [endpoint(m, completion="1e900")], "long-price": lambda m: [endpoint(m, completion="0." + "1" * 129)],
    "zero-tokens": lambda m: [endpoint(m, max_completion_tokens=0)], "float-tokens": lambda m: [endpoint(m, max_completion_tokens=Raw("8192.0"))],
    "true-tokens": lambda m: [endpoint(m, context_length=True)], "over-64-bits": lambda m: [endpoint(m, context_length=2**63)],
    "vast": lambda m: [endpoint(m, prompt="0", completion="0", context_length=2**63 - 1, max_completion_tokens=2**63 - 1)],
    "most": lambda m: [endpoint(m, prompt="0", completion="0", context_length=2**40, max_completion_tokens=2**31 - 1)],
    "blank-provider": lambda m: [endpoint(m), endpoint(m, provider_name=" ")], "number-tag": lambda m: [endpoint(m, tag=5)], "null-tag": lambda m: [endpoint(m, tag=None)],
    "elsewhere": lambda m: [endpoint(m, name="Other", tag="other")], "empty": lambda m: [], "odd-entry": lambda m: [endpoint(m), 5],
    "other-id": lambda m: (200, {"data": {"id": "acme/else", "endpoints": [endpoint(m)]}}), "no-data": lambda m: (200, []),
    "broken": lambda m: (200, Raw("{")), "failing": lambda m: (500, {}),
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, payload, headers=None):
        data = (payload if isinstance(payload, Raw) else dump(payload)).encode()
        self.send_response(status)
        for name, value in ({"Content-Type": "application/json", "Content-Length": str(len(data))} | (headers or {})).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        model = unquote(self.path).removeprefix("/api/v1/models/").removesuffix("/endpoints")
        entries = CATALOGS.get(model.partition("/")[2])
        if self.headers.get("Authorization") not in (f"Bearer {KEY}", f"Bearer {MANAGEMENT}"):
            return self.answer(401, {})
        # The key and the escaping of the path are part of the contract: they show in the answer.
        if entries is None or (":" in self.path and self.headers["Authorization"].endswith(MANAGEMENT)):
            return self.answer(404, {"error": {"code": 404}})
        found = entries(model)
        if isinstance(found, tuple):
            return self.answer(*found)
        self.answer(200, {"data": {"id": model, "endpoints": found}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = body.get("input", "")
        with self.server.lock:
            nth = self.server.calls[prompt]
            self.server.calls[prompt] += 1
        expected = {"input": prompt, "model": body.get("model"), "store": False, "stream": False,
                    "provider": {"order": [PROVIDER], "allow_fallbacks": False, "data_collection": "deny"}}
        cap = body.get("max_output_tokens")
        right = {k: v for k, v in body.items() if k != "max_output_tokens"} == expected and ("max_output_tokens" not in body or type(cap) is int)
        right = right and self.path == "/api/v1/responses" and self.headers.get("Authorization") == f"Bearer {KEY}"
        right = right and self.headers.get("X-OpenRouter-Metadata") == "enabled" and self.headers.get_content_type() == "application/json"
        if not right:
            print("unexpected provider request", self.path, body, file=sys.stderr)
            return self.answer(418, {"error": {"code": 418}, "usage": usage(), "created_at": 1})
        made = ANSWERS.get(prompt.split("|")[0], ANSWERS["plain"])(body, nth)
        if made is None:
            return self.connection.close()
        self.answer(*made)


def start():
    """The base URL of a server that lives as long as this process."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads, server.lock, server.calls = True, threading.Lock(), Counter()
    server.handle_error = lambda *_: None  # a client that timed out has gone
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


def settings(**more):
    return {"OPENROUTER_API_KEY": KEY, "OPENROUTER_BASE_URL": start(), "OPENROUTER_ALLOW_INSECURE_BASE_URL": "1"} | more
