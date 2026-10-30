#!/usr/bin/env python3
"""Local OpenRouter stand-in for the #758 consumption-limit E2E (compose.consumption-e2e.yaml).

It answers the two calls the gateway makes the way the live service did on 2026-10-30:

- `GET /api/v1/models/{author}/{slug}/endpoints` returns the catalog entry recorded for
  z-ai/glm-5.3-flash at Relace, with `max_prompt_tokens: null` and no `pricing.request`.
  An alias (`/models/triage-agent/endpoints`) or an escaped slash (`%2F`) answers the live
  404 body.
- `POST /api/v1/responses` returns a completed response with exact usage and cost. When the
  input carries an investigator state, the text is the next action of a short investigation:
  a hypothesis citing the incident's evidence, then a mitigation based on it.

`GET /__log` lists the received paths and statuses so the E2E can prove which model the
gateway priced. No credential is read or stored; the Authorization header is only required.
"""

import json
import os
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

MODEL = os.environ.get("FAKE_MODEL", "z-ai/glm-5.3-flash")
PROVIDER = os.environ.get("FAKE_PROVIDER", "relace")
PROMPT_PRICE, COMPLETION_PRICE = Decimal("0.0000000497"), Decimal("0.0000000701")
NOT_FOUND = {"error": {"message": "Not Found", "code": 404}}
LOG: list[dict] = []
LOCK = threading.Lock()


def catalog() -> dict:
    return {
        "data": {
            "id": MODEL,
            "endpoints": [
                {
                    "name": f"{PROVIDER} | {MODEL}",
                    "model_id": MODEL,
                    "provider_name": PROVIDER,
                    "tag": PROVIDER,
                    "context_length": 1048576,
                    "max_prompt_tokens": None,
                    "max_completion_tokens": 131072,
                    "pricing": {
                        "prompt": str(PROMPT_PRICE),
                        "completion": str(COMPLETION_PRICE),
                        "input_cache_read": "0.00000003",
                        "discount": 0,
                    },
                }
            ],
        }
    }


def next_action(prompt: str) -> str:
    if "State: " not in prompt:
        return "Fake OpenRouter reply."
    state = json.loads(prompt.split("State: ", 1)[1].split("\n", 1)[0])
    incident = state.get("incident", {})
    if incident.get("hypotheses"):
        return json.dumps(
            {
                "action": "propose_mitigation",
                "description": "Turn the paymentFailure feature flag off.",
                "steps": ["The operator sets paymentFailure to off in the flag service."],
                "risk": "low",
                "verification_check": "paymentservice error rate below 1% for ten minutes.",
                "based_on_hypothesis": incident["hypotheses"][0]["hypothesis_id"],
            }
        )
    evidence = state.get("collected_evidence") or incident.get("evidence") or []
    if not evidence:
        return json.dumps({"action": "request_human", "reason": "No evidence to cite."})
    return json.dumps(
        {
            "action": "propose_hypothesis",
            "statement": "The paymentFailure feature flag makes PaymentService/Charge fail.",
            "confidence": "medium",
            "supporting_evidence": [evidence[0]["evidence_id"]],
        }
    )


def response(body: dict) -> dict:
    text = next_action(body["input"])
    input_tokens, output_tokens = len(body["input"]) // 4 + 1, len(text) // 4 + 1
    cost = PROMPT_PRICE * input_tokens + COMPLETION_PRICE * output_tokens
    return {
        "id": f"gen-{uuid4().hex}",
        "model": MODEL,
        "status": "completed",
        "created_at": int(time.time()),
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text}],
            }
        ],
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "cost": float(cost),
        },
        "openrouter_metadata": {
            "requested": MODEL,
            "strategy": "direct",
            "attempt": 1,
            "endpoints": {
                "total": 1,
                "available": [{"provider": PROVIDER, "model": MODEL, "selected": True}],
            },
            "attempts": [{"provider": PROVIDER, "model": MODEL, "status": 200}],
        },
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        return

    def _send(self, status: int, payload: object) -> None:
        if self.path != "/__log":
            with LOCK:
                LOG.append({"method": self.command, "path": self.path, "status": status})
        encoded = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:
        if self.path == "/health":
            return self._send(200, {"status": "ok"})
        if self.path == "/__log":
            with LOCK:
                return self._send(200, list(LOG))
        if not self.headers.get("Authorization", "").startswith("Bearer "):
            return self._send(401, {"error": {"message": "No auth credentials", "code": 401}})
        if self.path == f"/api/v1/models/{MODEL}/endpoints":
            return self._send(200, catalog())
        return self._send(404, NOT_FOUND)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path != "/api/v1/responses" or body.get("model") != MODEL:
            return self._send(404, NOT_FOUND)
        return self._send(200, response(body))


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
