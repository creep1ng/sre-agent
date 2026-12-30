#!/usr/bin/env python3
"""E2E: a credential change applies to the next request, also while the API is busy verifying keys.

Against a running API, over HTTP only. For each change (revoke, rotate, expire, inactivate the
principal) 20 clients use one key without pause, and the change is made under them, twice: with
the key in use, and with 12 of the clients sending wrong keys with its real prefix, so that
verifications queue. It fails if a request sent after the change was accepted, or if an acceptance
arrived more than LATE seconds after it: that request waited with rows read before the change. The
change is committed when its response arrives; an expiry is its own instant, so run this on the
API's host.

    docker compose --profile checks run --rm --no-deps -e API_URL=http://api:8000 \
      -e ADMIN_HUMAN_API_KEY python-checks python scripts/credential_changes_e2e.py

Creates principals `e2e-keys-*`. Writes $ARTIFACT_DIR/credential-changes-e2e.txt (default: a new
temporary directory); exits 1 on a failure.
"""

import http.client
import json
import os
import secrets
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

API, ADMIN = urlsplit(os.environ["API_URL"]), os.environ["ADMIN_HUMAN_API_KEY"]
CLIENTS, WRONG, LATE = 20, 12, 0.15
lines: list[str] = []
failed: list[str] = []


def check(name: str, ok: bool, observed: object) -> None:
    lines.append(f"{'PASS' if ok else 'FAIL'} {name}: {observed}")
    print(lines[-1], flush=True)
    if not ok:
        failed.append(name)


def connect() -> http.client.HTTPConnection:
    return http.client.HTTPConnection(API.hostname or "", API.port, timeout=120)


def call(method: str, path: str, body: object = None, key: str = ADMIN):
    connection = connect()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    headers["Idempotency-Key"] = f"e2e-keys-{secrets.token_hex(12)}"
    connection.request(method, path, None if body is None else json.dumps(body), headers)
    response = connection.getresponse()
    payload = response.read()
    connection.close()
    return response.status, json.loads(payload) if payload else None


class Clients:
    """Threads that ask who they are without pause; one (sent, answered, status) per request."""

    def __init__(self, count: int, key: str) -> None:
        self.answers: list[tuple[float, float, int]] = []
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=self._run, args=(key,)) for _ in range(count)]
        for thread in self._threads:
            thread.start()

    def _run(self, key: str) -> None:
        connection = connect()
        while not self._stop.is_set():
            sent = time.time()
            connection.request("GET", "/v1/whoami", headers={"Authorization": f"Bearer {key}"})
            response = connection.getresponse()
            response.read()
            self.answers.append((sent, time.time(), response.status))

    def stop(self) -> list[tuple[float, float, int]]:
        self._stop.set()
        for thread in self._threads:
            thread.join()
        return self.answers


def set_status(principal: str, status: str) -> int:
    stored = call("GET", f"/v1/principals/{principal}")[1]
    body = {"status": status, "expected_updated_at": stored["updated_at"]}
    return call("PUT", f"/v1/principals/{principal}/status", body)[0]


def scenario(change: str, wrong: int) -> None:
    principal = f"e2e-keys-{secrets.token_hex(6)}"
    new = {"principal_id": principal, "kind": "human", "display_name": "Credential changes E2E"}
    assert call("POST", "/v1/principals", new)[0] == 201
    expiry = datetime.now(UTC) + timedelta(seconds=4)
    body = {"expires_at": expiry.isoformat()} if change == "expire" else {}
    issued = call("POST", f"/v1/principals/{principal}/credentials", body)[1]
    key, credential = issued["key"], issued["credential"]["credential_id"]
    name = f"{change}, {f'{wrong} clients with wrong keys' if wrong else 'key in use'}"

    flood = Clients(wrong, key[:-1] + ("A" if key[-1] != "A" else "B"))
    right = Clients(CLIENTS - wrong, key)
    time.sleep(1.5)
    after: list[tuple[str, int, int]] = []  # (what, status, expected status) after the change
    if change == "revoke":
        assert call("DELETE", f"/v1/credentials/{credential}")[0] == 204
    elif change == "rotate":
        status, rotated = call("POST", f"/v1/credentials/{credential}/rotation", {})
        assert status == 201, rotated
    elif change == "inactivate":
        assert set_status(principal, "inactive") == 200
    else:
        time.sleep(max(0.0, expiry.timestamp() - time.time()))
    changed = expiry.timestamp() if change == "expire" else time.time()
    time.sleep(1.5)
    answers, refused = right.stop(), flood.stop()

    if change == "rotate":
        after.append(("new key", call("GET", "/v1/whoami", key=rotated["issuance"]["key"])[0], 200))
    if change == "inactivate":
        assert set_status(principal, "active") == 200
        after.append(("active again", call("GET", "/v1/whoami", key=key)[0], 200))
    accepted = [answer for answer in answers if answer[2] == 200]
    later = [answer for answer in answers if answer[0] > changed]
    wrongly = [answer for answer in later if answer[2] != 401]
    last = max((answered - changed for _, answered, _ in accepted), default=0.0)
    wrong_accepted = sum(status != 401 for _, _, status in refused)
    ok = bool(accepted) and bool(later) and not wrongly and not wrong_accepted and last <= LATE
    ok = ok and all(found == expected for _, found, expected in after)
    observed = (
        f"{len(accepted)} accepted before; {len(later)} sent after the change, {len(wrongly)} of "
        f"them not refused; last acceptance arrived {last * 1000:+.0f} ms from it"
    )
    if wrong:
        observed += f"; {len(refused)} wrong keys, {wrong_accepted} not refused"
    check(name, ok, f"{observed}; then {after}" if after else observed)


for wrong_clients in (0, WRONG):
    for kind in ("revoke", "rotate", "expire", "inactivate"):
        scenario(kind, wrong_clients)
lines.append(f"{len(failed)} failed: {failed}" if failed else "All checks passed.")
print(lines[-1])
directory = Path(os.environ.get("ARTIFACT_DIR") or tempfile.mkdtemp())
(directory / "credential-changes-e2e.txt").write_text("\n".join(lines) + "\n")
print(f"Report: {directory / 'credential-changes-e2e.txt'}")
sys.exit(bool(failed))
