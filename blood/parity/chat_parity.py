#!/usr/bin/env python3
"""Differential check of the Blood Telegram gateway against the Python one.

Each group runs both programs on twin databases, each against its own copy of the fake Bot API of
`tests/fake_telegram.py`, reached through a proxy that records every call and can fail one on
purpose; nothing reaches the real Telegram. The calls (method and body), the output and exit code
of the operator commands and every table row must be equal once generated values are replaced.

    python3 blood/parity/chat_parity.py [group ...]      # exit 1 on a difference
"""
import concurrent.futures, http.client, http.server, json, os, re, signal, subprocess, sys, tempfile, threading, time, traceback
from pathlib import Path

from parity import HERE, ROOT, difference, dsn, free_port, psql
from seeds_parity import IMAGE, TEMPLATE, Twin, Worker, template

BINARY = os.environ.get("BLOOD_CHAT", str(HERE.parent / "sre-chat"))
TOKEN = "7000001:fake-e2e-token"
HEX64, CODE = re.compile(r"\b[0-9a-f]{64}\b"), re.compile(r"start=([A-Za-z0-9_-]{32})\b")
FAKES = ("import sys, uvicorn, multiprocessing as m; sys.path.insert(0, '/fake'); "
         "ps = [m.Process(target=uvicorn.run, args=('fake_telegram:app',), kwargs=dict(host='127.0.0.1', port=int(p), log_level='warning')) for p in sys.argv[1:]]; [p.start() for p in ps]; [p.join() for p in ps]")


class Proxy:
    """Forwards to the fake Bot API, records what the gateway asked, and answers what is planned."""

    def __init__(self, upstream):
        self.lock, self.calls, self.plan, proxy = threading.Lock(), [], {}, self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version, log_message = "HTTP/1.1", lambda *_: None

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                method = self.path.rsplit("/", 1)[1]
                with proxy.lock:
                    proxy.calls.append((method, self.path.startswith(f"/bot{TOKEN}/"), json.loads(raw)))
                    planned = proxy.plan.get(method)
                    step = planned.pop(0) if planned else None
                if step == "drop":
                    self.connection.shutdown(2)
                    self.close_connection = True
                    return
                status, body = step or proxy.forward(upstream, self.path, raw)
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    self.close_connection = True  # the gateway stopped during its long poll

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads, handle_error = True, lambda *_: None

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def forward(port, path, raw, method="POST"):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=40)
        connection.request(method, path, raw, {"Content-Type": "application/json"})
        answer = connection.getresponse()
        return answer.status, answer.read()

    def named(self, *methods):
        with self.lock:
            return [c for c in self.calls if c[0] in methods]


class Side(Twin):
    def __init__(self, kind, name, upstream):
        super().__init__(f"parity_chat_{kind}_{name}_{os.getpid()}")
        self.kind, self.name, self.upstream, self.proxy, self.process = kind, name, upstream, Proxy(upstream), None
        psql("postgres", f"CREATE DATABASE {self.database} TEMPLATE {TEMPLATE}")
        self.log = open(Path(tempfile.gettempdir()) / f"{self.database}.log", "w")

    def env(self, change):
        base = {"DATABASE_URL": dsn(self.database) if self.kind == "python" else dsn(self.database, "postgres", "?sslmode=disable"), "TELEGRAM_BOT_TOKEN": TOKEN,
                "TELEGRAM_API_URL": f"http://127.0.0.1:{self.proxy.port}", "TELEGRAM_POLL_TIMEOUT_SECONDS": "2", "TELEGRAM_DIGEST_HOUR": "off"}
        return {k: v for k, v in (base | change).items() if v is not None}

    def command(self, args, change, name=None):
        env = self.env(change)
        if self.kind == "blood":
            return [BINARY, *args], env
        flags = [part for k, v in env.items() for part in ("-e", f"{k}={v}")]
        return ["docker", "run", "--rm", *(["--name", name] if name else []), "--network", "host", *flags, IMAGE, "python", "-m", "sre_agent.chat.telegram", *args], None

    def run(self, args, change):
        if self.kind == "python":
            done = Worker.lend(args, self.env(change))
        else:
            done = subprocess.run([BINARY, *args], env=self.env(change), capture_output=True, text=True, timeout=40)
        if found := CODE.search(done.stdout):
            self.code = found.group(1)
        self.log.write(done.stderr)
        return {"exit": done.returncode, "out": self.normal(CODE.sub("start=<code>", done.stdout))}

    def start(self, change):
        self.container = f"parity-chat-{os.getpid()}-{self.proxy.port}"
        command, env = self.command(["gateway"], change, self.container)
        self.process = subprocess.Popen(command, env=env, stdout=self.log, stderr=self.log)

    def stop(self):
        """A polite stop, as Compose sends it: the exit code, and whether it came within 5 s."""
        if self.process is None or self.process.poll() is not None:
            return self.process and self.process.returncode
        began = time.monotonic()
        if self.kind == "python":
            subprocess.run(["docker", "kill", "-s", "TERM", self.container], capture_output=True)
        else:
            self.process.send_signal(signal.SIGTERM)
        code = self.process.wait(30)
        return code, time.monotonic() - began < 5

    def test(self, path, body=None):
        return json.loads(self.proxy.forward(self.upstream, "/_test/" + path, json.dumps(body or {}).encode(), "POST" if body is not None else "GET")[1])

    def one(self, sql):
        return psql(self.database, sql).strip()

    def normal(self, value):
        value = json.loads(HEX64.sub(lambda m: self.seen.setdefault(m.group(0), f"<hex{sum(v.startswith('<hex') for v in self.seen.values())}>"), json.dumps(value)))
        return super().normal(value)

    def evidence(self):
        polls = self.proxy.named("getUpdates")
        calls = {m: self.normal([c[1:] for c in self.proxy.named(m)]) for m in ("sendMessage", "editMessageText", "answerCallbackQuery")}
        return {"calls": calls, "first poll": polls[0][1:] if polls else None, "last offset": polls[-1][2]["offset"] if polls else None, "rows": self.rows()}


class Group:
    def __init__(self, name, ports):
        self.name, self.failures, self.count, self.sides = name, [], 0, []
        self.pool = concurrent.futures.ThreadPoolExecutor(2)
        for kind, port in zip(("python", "blood"), ports):
            self.sides.append(Side(kind, name, port))

    def each(self, action):
        return list(self.pool.map(action, self.sides))

    def compare(self, title, values, expected=None):
        self.count += 1
        found = difference(*values)
        if expected is not None and values[0] != expected:
            found.append(f"the case expects {expected!r}, python gave {values[0]!r}")
        if found:
            self.failures.append((title, found))

    def run(self, args, code, **change):
        done = self.each(lambda s: s.run(args, change))
        self.compare(" ".join(args) + str(change or ""), done)
        if done[0]["exit"] != code:
            self.failures.append((" ".join(args), [f"the case expects exit {code}, python gave {done[0]}"]))
        return done

    def sql(self, text):
        self.each(lambda s: psql(s.database, text))

    def gateway(self, **change):
        self.each(lambda s: s.start(change))
        self.until("the gateway polls", lambda s: s.proxy.named("getUpdates"))

    def until(self, what, ready, limit=30):
        def wait(side):
            for _ in range(int(limit / 0.1)):
                if ready(side):
                    return
                time.sleep(0.1)
            raise RuntimeError(f"{side.kind} {self.name}: waited too long until {what}")
        self.each(wait)

    def drained(self):
        self.until("the outbox is empty", lambda s: s.one("SELECT count(*) FROM incident.chat_outbox WHERE sent_at IS NULL AND attempts < 10 AND next_attempt_at < clock_timestamp() + interval '20 seconds'") == "0")

    def say(self, chat, text, **more):
        """One message, waited for until its update is confirmed."""
        made = self.each(lambda s: s.test("messages", {"chat_id": chat, "text": text(s) if callable(text) else text} | more))
        self.confirmed(made[0]["update_id"])

    def tap(self, chat, data, **more):
        made = self.each(lambda s: s.test("taps", {"chat_id": chat, "message_id": 1, "data": data} | more))
        self.confirmed(made[0]["update_id"])

    def confirmed(self, update):
        self.until(f"update {update} is confirmed", lambda s: (s.proxy.named("getUpdates")[-1][2]["offset"] or 0) > update)

    def plan(self, **steps):
        for side in self.sides:
            with side.proxy.lock:
                side.proxy.plan = {method: list(planned) for method, planned in steps.items()}

    def settle(self, title):
        self.drained()
        self.compare(title, self.each(lambda s: s.evidence()))

    def stop(self):
        self.compare("stops on SIGTERM", self.each(lambda s: s.stop()), (0, True))


def quoted(value):
    return "NULL" if value is None else str(value) if isinstance(value, int) else "'" + (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).replace("'", "''") + "'"


def insert(table, *rows):
    """Rows as they are, without the triggers that would add others."""
    lines = "".join(f"INSERT INTO {table} ({', '.join(r)}) VALUES ({', '.join(quoted(v) for v in r.values())});\n" for r in rows)
    return f"SET session_replication_role = replica;\n{lines}SET session_replication_role = DEFAULT;\n"


T0 = "2026-12-01T10:00:00+00:00"
PEOPLE = "".join(insert("principals", {"principal_id": i, "kind": k, "display_name": n, "status": s, "created_at": T0, "updated_at": T0})
                 for i, k, n, s in (("ana", "human", "Ana Ñ", "active"), ("bot-one", "agent", "Bot", "active"), ("gone", "human", "Gone", "inactive")))


def linked(chat, principal="ana", user=None):
    code = f"{chat:064x}"
    return insert("incident.chat_link_codes", {"code_sha256": code, "created_at": T0, "expires_at": T0, "used_at": T0, "used_by_chat_id": chat, "principal_id": principal}) + \
        insert("incident.chat_links", {"chat_id": chat, "code_sha256": code, "linked_at": T0, "principal_id": principal, "telegram_user_id": user or chat})


def incident(name, state, version=3):
    return insert("incident.incidents", {"incident_id": name, "state": state, "version": version, "created_at": T0, "updated_at": T0})


def queued(chat, kind, key, payload, **more):
    return insert("incident.chat_outbox", {"chat_id": chat, "kind": kind, "dedup_key": key, "payload": payload} | more)


def event(name, run, kind, payload, sequence=1):
    return insert("incident.run_events", {"event_id": name, "incident_id": "x", "run_id": run, "sequence": sequence, "kind": kind, "payload": payload, "occurred_at": T0})


def decided(name, incident_id, run, transition, at, outcome="approve", actor="ana", channel="console"):
    document = {"transition_id": transition, "decided_at": at, "outcome": outcome, "channel": channel, "actor_reference": {"principal_id": actor} if actor else None}
    return insert("incident.decisions", {"decision_id": name, "incident_id": incident_id, "run_id": run, "document": document, "decided_at": at})


def proposal(chat, incident_id, token, mitigation="mit-1", principal="ana", version=3, **more):
    return {"incident_id": incident_id, "run_id": f"run-{incident_id}", "mitigation_id": mitigation, "proposed_at": "2026-12-01T10:05:00+00:00", "link": f"{chat:064x}",
            "principal_id": principal, "token": token, "incident_version": version} | more


def waiting(**strategy):
    return {"alert": {"service": "checkout", "observed_at": "2026-12-01T10:00:00Z", "summary": "checkout: 62.5% of spans failed over the last 5m (threshold 5%). More"},
            "hypotheses": [{"hypothesis_id": "h1", "statement": "**Causa:** El pago **falla**\n**Evidencia:** y", "title": "Fallan los\u200b  cobros"}, {"hypothesis_id": "h2", "statement": "Otra", "title": None}, "odd"],
            "mitigation_strategy": {"mitigation_id": "mit-1", "approval_status": "pending", "based_on_hypothesis": "h1", "description": "Volver a 1.4.0", "risk": "medium",
                                    "operation": {"operation": "deployment.rollback", "service": "checkout"}} | strategy}


def links(g):
    g.sql(PEOPLE)
    g.run([], 2), g.run(["nope"], 2), g.run(["link"], 2), g.run(["link", "--principal", "ana", "--ttl-seconds", "0"], 2), g.run(["unlink"], 2), g.run(["unlink", "x"], 2)
    g.run(["links"], 0), g.run(["links"], 1, DATABASE_URL=None), g.run(["gateway"], 1, TELEGRAM_BOT_TOKEN=None), g.run(["gateway"], 1, TELEGRAM_DIGEST_HOUR="24"), g.run(["gateway"], 1, TELEGRAM_BOT_TOKEN="other")
    g.run(["link", "--principal", "bot-one"], 1), g.run(["link", "--principal", "gone"], 1), g.run(["link", "--principal", "nobody"], 1), g.run(["link", "--principal", "ana"], 1, TELEGRAM_BOT_TOKEN="other")
    g.run(["link", "--principal", "ana", "--ttl-seconds=60"], 0)
    g.gateway()
    g.say(5, "hola"), g.say(5, "otra vez"), g.say(5, "/start"), g.say(5, "/start nope-nope"), g.say(-70, lambda s: f"/start {s.code}", chat_type="group", from_id=5)
    g.say(6, lambda s: f" \u00a0/start   {s.code} \n"), g.say(5, lambda s: f"/start {s.code}"), g.say(6, "ya vinculado")
    g.settle("linking")
    g.run(["link", "--principal", "ana"], 0)
    g.sql("UPDATE incident.chat_link_codes SET expires_at = now() WHERE used_at IS NULL")
    g.say(8, lambda s: f"/start {s.code}")
    g.run(["link", "--principal", "ana"], 0)
    g.say(6, lambda s: f"/start {s.code}")
    g.settle("an expired code, and a chat that links again")
    g.run(["links"], 0)
    g.stop()
    g.sql(queued(6, "link_confirmed", "later", {}))
    g.run(["unlink", "6"], 0), g.run(["unlink", "6"], 0), g.run(["unlink", "-70"], 0), g.run(["links"], 0)
    g.compare("after unlinking", g.each(lambda s: s.rows()))


def cases():
    """(kind, payload, SQL it needs): every message and every way it reads."""
    out, n = [], 0
    label = lambda state: ("investigation_ack", {"incident_id": f"i{n}", "run_id": "r"}, incident(f"i{n}", state))
    summaries = ("checkout: 62.5% of spans failed over the last 5m (threshold 5%). Evidence", "a:b:  P95 of server spans is 1200.51 ms over the last 5m (threshold 750. ms)", "c: 1.2.3% of spans failed over the last 5m (threshold 5%)",
                 "c: 2.5 % of spans failed over the last 5m\n(threshold 5%)", "élan stopped. Then more.", "v1.2 is out... now", "no end", "ends!", "¿qué? sí", "", ".", "x..", "c d: 5% of spans failed over the last 5m (threshold 5%)")
    for state in [{"alert": {"summary": s}} for s in summaries] + [{}, {"alert": None}, {"alert": {"summary": 5}}, {"alert": "x", "hypotheses": {}}] + [
            {"hypotheses": [{"title": t}], "alert": {"summary": "Alert words."}} for t in ("Título corto", " con\u00a0 espacios\u202e ", "dos\nlíneas", "línea al final\n", "x" * 60, "x" * 61, "\u200b", 7)]:
        n += 1
        out.append(label(state))
    out.append(("investigation_ack", {"incident_id": "absent", "run_id": "r"}, ""))
    out.append(("investigation_ack", {"incident_id": "absent"}, ""))
    out.append(("reinvestigation_exhausted", {"incident_id": "i1", "failed": 2}, ""))
    success = {"status": "success", "phase": "outcome"}
    for receipt, outcome in ((success, {"action": "propose_hypothesis", "confidence": "high", "statement": "**Causa:** x **y**\nz"}), (success, {"action": "propose_hypothesis", "confidence": 0.75, "statement": "sin marca\notra"}),
                             (success, {"action": "propose_hypothesis"}), (success, {"action": "propose_mitigation"}), (success, {"action": "conclude", "summary": "y" * 4200}), (success, {"action": "conclude", "summary": "ñ😀" * 1960}),
                             (success, {"action": "request_human", "reason": "no sé"}), (success, {}), (success, None), (success, "text"), ({"status": "failed", "reason_code": "tool_timeout"}, {"action": "conclude", "summary": "z"}),
                             ({"status": "failed", "reason_code": "brand_new"}, None), ({"status": "cancelled", "reason_code": None}, None), ({}, None), (None, None)):
        n += 1
        rows = event(f"e{n}", f"r{n}", "dispatch_receipt", {"dispatch_receipt": receipt})
        rows += (event(f"o{n}", f"r{n}", "investigation_result", {"outcome": {"action": "old"}}, 2) + event(f"p{n}", f"r{n}", "investigation_result", {"outcome": outcome}, 3)) if outcome is not None else ""
        out.append(("investigation_conclusion", {"incident_id": "i1", "run_id": f"r{n}", "event_id": f"e{n}"}, rows))
    out.append(("investigation_conclusion", {"incident_id": "i1", "run_id": "r", "event_id": "absent"}, ""))
    changes = [{"change_id": f"c{i}", "source": "ci", "external_id": str(i), "service": s, "kind": k, "status": "succeeded", "version": v, "occurred_at": at, "recorded_at": T0, "recorded_by": "x"}
               for i, (s, k, v, at) in enumerate((("checkout", "deploy", "1.5.0", "2026-12-01T09:30:00Z"), ("checkout", "deploy", "1.4.9", "2026-12-01T08:30:00Z"), ("checkout", "rollback", "x", "2026-12-01T09:50:00Z"),
                                                  ("old", "deploy", "1", "2026-11-29T09:30:00Z"), ("bare", "deploy", None, "2026-07-01T02:00:00Z")))]
    first = insert("incident.change_events", *changes)
    at = lambda clock: f"2026-12-01T{clock}+00:00"
    ways = [
        (waiting(), {}, ""), (waiting(), {"principal_id": None}, ""), (waiting(description="", risk="odd", operation=None, based_on_hypothesis="none"), {}, ""), (waiting(operation={"operation": "x"}), {}, ""), (waiting(operation="text"), {}, ""),
        ({"mitigation_strategy": {"mitigation_id": "mit-1", "approval_status": "pending"}, "alert": {"service": "old", "observed_at": "2026-12-01T10:00:00Z"}}, {}, ""),
        ({"mitigation_strategy": {"mitigation_id": "mit-1", "approval_status": "pending"}, "alert": {"service": "bare", "observed_at": "2026-07-01T03:00:00+02:00"}}, {}, ""), ({"alert": {"service": None}}, {}, ""),
        (waiting() | {"hypotheses": []}, {}, ""), (waiting() | {"hypotheses": [{"statement": 5}]}, {}, ""), ({}, {}, ""), (waiting(), {"mitigation_id": "mit-2"}, ""), (waiting(approval_status="approved"), {}, "")]
    for transition, outcome, actor, channel in (("apply_mitigation", "approve", "ana", "telegram"), ("apply_mitigation", "approve", "bot-one", "console"), ("apply_mitigation", "approve", "unknown", None), ("reject_mitigation", "reject", "ana", "console"),
                                                ("reject_mitigation", "request_changes", None, "console"), ("reject_mitigation", "odd", "ana", "console")):
        ways.append((waiting(approval_status="approved"), {}, [(transition, at("10:06:00.5"), outcome, actor, channel)]))
    for passed, moment in (("verification_passed", "10:07:59.0"), ("verification_passed", "10:06:03.0"), ("verification_passed", "10:06:02.0"), ("verification_passed", "10:08:30.5"), ("verification_passed", "10:08:00.5"), ("verification_failed", "10:09:00")):
        ways.append((waiting(approval_status="approved"), {}, [("apply_mitigation", at("10:06:00.5"), "approve", "ana", "telegram"), (passed, at(moment), None, None, "system"), ("verification_failed", at("11:00:00"), None, None, "system")]))
    ways.append((waiting(approval_status="approved"), {}, [("apply_mitigation", at("10:00:00"), "approve", "ana", "telegram")]))
    for state, more, happened in ways:
        n += 1
        rows = incident(f"i{n}", state) + first + "".join(decided(f"d{n}-{i}", f"i{n}", f"run-i{n}", t, when, o, a, c) for i, (t, when, o, a, c) in enumerate(happened))
        first = ""
        out.append(("mitigation_decision", proposal(100, f"i{n}", f"{n:032x}") | more, rows))
    out.append(("mitigation_decision", proposal(100, "absent", "0" * 32), ""))
    out.append(("mitigation_decision", {k: v for k, v in proposal(100, "i1", "0" * 32).items() if k != "mitigation_id"}, ""))
    out += [(kind, {}, "") for kind in ("link_confirmed", "link_rejected", "link_private_only", "not_linked", "unknown_kind", "decision_update", "daily_digest")]
    out += [("daily_digest", {"since": "2026-01-01T00:00:00+00:00", "until": "2026-01-02T00:00:00+00:00", "timezone": z}, "") for z in ("Nowhere/City", "", None, "Asia/Kolkata")]
    out.append(("daily_digest", {"since": "yesterday", "until": "2026-01-02T00:00:00+00:00"}, ""))
    return out


def told(g, **settings):
    everything = cases()
    g.sql(PEOPLE + "".join(rows for _, _, rows in everything) + "".join(queued(100 + i % 7, kind, f"k{i}", payload) for i, (kind, payload, _) in enumerate(everything)))
    g.gateway(**settings)
    g.settle("every message")
    g.stop()


def messages(g):
    told(g)


def messages_in_bogota(g):
    told(g, TELEGRAM_TIMEZONE="America/Bogota", CONSOLE_PUBLIC_URL=" https://console.example.com/ ")


def messages_in_kolkata(g):
    told(g, TELEGRAM_DIGEST_TIMEZONE="Asia/Kolkata", CONSOLE_PUBLIC_URL="http://localhost:8080")


def edits(g):
    A, B = "a" * 32, "b" * 32
    g.sql(PEOPLE + linked(200) + linked(201) + incident("inc-e", waiting()) + incident("inc-f", waiting()) + queued(200, "mitigation_decision", "m1", proposal(200, "inc-e", A)) + queued(201, "mitigation_decision", "m2", proposal(201, "inc-f", B))
          + queued(201, "mitigation_decision", "m3", proposal(201, "inc-f", "c" * 32), attempts=10))
    g.gateway(CONSOLE_PUBLIC_URL="https://console.example.com", TELEGRAM_TIMEZONE="Europe/Madrid")
    g.drained()
    when = "2026-12-01T10:20:00+00:00"
    update = lambda target, key, chat=200, **more: queued(chat, "decision_update", key, {"target": target, "incident_id": "x"} | more)
    g.sql(update(1, "u1")), g.drained()
    g.sql(update(1, "u2", refused="execution_failed", at=when)), g.drained()
    g.sql(update(1, "u3", refused="odd_code", at=when)), g.drained()
    g.sql(update(1, "u4", stale=True)), g.drained()
    g.sql(update(3, "u5", 201, refused="executor_unavailable", at=when) + update(99, "u6", 201) + update(2, "u7", 201, refused="executor_unavailable")), g.drained()
    g.sql("UPDATE incident.incidents SET state = jsonb_set(state, '{mitigation_strategy,approval_status}', '\"approved\"')")
    g.sql(insert("incident.runs", {"run_id": "run-inc-e", "incident_id": "inc-e", "state": {}, "created_at": T0, "updated_at": T0}))
    document = {"transition_id": "apply_mitigation", "decided_at": when, "outcome": "approve", "channel": "telegram", "actor_reference": {"principal_id": "ana"}}
    g.sql(f"INSERT INTO incident.decisions (decision_id, incident_id, run_id, document, decided_at) VALUES ('dec-1', 'inc-e', 'run-inc-e', {quoted(document)}, '{when}')"), g.drained()
    g.sql(update(1, "u8", 200)), g.drained()
    g.plan(editMessageText=[(403, b'{"ok": false, "description": "Forbidden"}')])
    g.sql(update(2, "u9", 201))
    g.settle("edits")
    g.stop()


def decisions(g):
    tokens = [f"{n:032x}" for n in range(16)]
    g.sql(PEOPLE + linked(300) + linked(301, None) + linked(302, "gone") + linked(303, "erased") + "".join(incident(f"inc-{n}", waiting()) for n in range(12))
          + "".join(queued(300, "mitigation_decision", f"m{n}", proposal(300, f"inc-{n}", tokens[n]), attempts=10) for n in range(10))
          + queued(301, "mitigation_decision", "old", proposal(301, "inc-10", tokens[10], principal=None), attempts=10) + queued(302, "mitigation_decision", "out", proposal(302, "inc-11", tokens[11], principal="gone"), attempts=10)
          + queued(303, "mitigation_decision", "erased", proposal(303, "inc-11", tokens[12], principal="erased"), attempts=10))
    # The API's part: each queued tap gets the outcome its token was given here.
    given = {tokens[0]: (200, None), tokens[1]: (409, "precondition_failed"), tokens[2]: (409, "incident_changed"), tokens[3]: (401, "x"), tokens[4]: (403, "y"), tokens[5]: (500, None), tokens[7]: (409, "version_conflict"), tokens[11]: (403, "z"), tokens[12]: (503, "executor_unavailable")}
    approve = "UPDATE incident.incidents SET state = jsonb_set(state, '{{mitigation_strategy,approval_status}}', '\"approved\"') WHERE incident_id = 'inc-0';" + decided("dec-0", "inc-0", "run-inc-0", "apply_mitigation", "2026-12-01T10:06:00+00:00", channel="telegram")
    stopped = threading.Event()
    def api(side):
        while not stopped.is_set():
            for key in side.one("SELECT idempotency_key FROM incident.chat_taps WHERE done_at IS NULL").split():
                if key[-32:] in given:
                    status, code = given[key[-32:]]
                    if key[-32:] == tokens[0]:
                        psql(side.database, approve.replace("{{", "{").replace("}}", "}"), check=False)
                    psql(side.database, f"UPDATE incident.chat_taps SET done_at = now(), status_code = {status}, error_code = {quoted(code)}, attempts = 1 WHERE idempotency_key = '{key}'")
            time.sleep(0.1)
    workers = [threading.Thread(target=api, args=(s,)) for s in g.sides]
    [w.start() for w in workers]
    try:
        g.gateway()
        for chat, data, more in ((300, "x:" + tokens[0], {}), (300, "a:short", {}), (300, "a:" + tokens[0] + "\n", {}), (300, "a:" + "f" * 32, {}), (300, "a:" + tokens[0], {"from_id": 9}), (301, "a:" + tokens[10], {}), (999, "a:" + tokens[0], {}), (301, "a:" + tokens[0], {}),
                                 (300, "a:" + tokens[0], {}), (300, "a:" + tokens[0], {}), (300, "r:" + tokens[0], {}), (300, "a:" + tokens[1], {}), (300, "r:" + tokens[1], {}), (300, "a:" + tokens[1], {}), (300, "a:" + tokens[2], {}), (300, "a:" + tokens[3], {}),
                                 (300, "a:" + tokens[4], {}), (300, "a:" + tokens[5], {}), (300, "r:" + tokens[7], {}), (302, "a:" + tokens[11], {}), (303, "a:" + tokens[12], {})):
            g.tap(chat, data, **more)
        g.plan(answerCallbackQuery=[(400, b'{"ok": false, "description": "Bad Request: query is too old"}')])
        g.tap(300, "a:" + tokens[1])
        g.tap(300, "a:" + tokens[6])  # nobody answers this one: it is still under way after 8 seconds
        g.settle("every tap")
        g.stop()
    finally:
        stopped.set()
        [w.join() for w in workers]


def failures(g):
    no = lambda status, **more: (status, json.dumps({"ok": False, "description": f"no {status}"} | more).encode())
    seconds = "SELECT dedup_key, attempts, round(extract(epoch FROM next_attempt_at - clock_timestamp()) / 10) FROM incident.chat_outbox WHERE sent_at IS NULL ORDER BY 1"
    ok = (200, b'{"ok": true, "result": {"message_id": 77}}')
    g.sql(PEOPLE)
    g.gateway()
    for name, steps, attempts in (("bad gateway, then sent", [no(502)], 0), ("busy", [no(429, parameters={"retry_after": 300})], 0), ("blocked", [no(403)], 0), ("malformed", [no(400)], 0), ("closed, then sent", ["drop"], 0), ("not ok, then sent", [(200, b'{"ok": false}')], 0),
                                  ("not JSON, then sent", [(200, b"<html>")], 0), ("bad token later", [no(401)], 5), ("late", [no(500)], 8), ("the last attempt", [no(500)], 9), ("long reason", [no(400, description="ñ" * 300)], 0), ("null retry", [no(500, parameters=None)], 5), ("plain", [ok], 0)):
        g.plan(sendMessage=steps)
        g.sql(queued(400 + len(name), "link_confirmed", name, {}, attempts=attempts))
        g.drained()
        g.compare(f"{name}: when it is tried again", g.each(lambda s: s.one(seconds)))
        g.sql("UPDATE incident.chat_outbox SET attempts = 10 WHERE sent_at IS NULL")
    g.plan(getUpdates=[no(500), "drop"])
    time.sleep(4.5)
    odd = [{"update_id": 1, "message": {"text": "no chat"}}, {"update_id": 2, "message": {"chat": {"id": 7}, "text": 5}}, {"update_id": 3, "edited_message": {}}, {"update_id": 4, "message": {"chat": {"id": 7, "type": "private"}, "text": "hola"}}, {"update_id": 5, "message": None}]
    g.plan(getUpdates=[(200, json.dumps({"ok": True, "result": odd}).encode())])
    g.confirmed(5)
    broken = [{"update_id": 6, "callback_query": {"data": "a:x"}}, {"update_id": 7, "message": {"chat": {"id": 8}, "text": "/start x"}}]
    g.plan(getUpdates=[(200, json.dumps({"ok": True, "result": broken}).encode())] * 5)
    g.confirmed(7)
    g.settle("updates that cannot be handled are skipped after five attempts")
    g.stop()
    g.compare("getMe failed", g.each(lambda s: (s.proxy.plan.update(getMe=[no(500)]), s.run(["gateway"], {}))[1]))


def digests(g):
    def happened(n, decision, title, reason, at):
        return {"event_kind": "change", "event_id": f"ev{n}", "title": title, "occurred_at": at, "decision": decision, "rule": "r", "reason": reason, "decided_at": at}
    rows = [happened(n, d, t, r, at) for n, (d, t, r, at) in enumerate((("interrupt", "Uno", "a", "2026-12-01T09:00:00Z"), ("interrupt", "Uno", "a", "2026-12-01T09:01:00Z"), ("digest", "Dos ñ", "b", "2026-12-01T08:00:00Z"), ("ignore", "No", "c", "2026-12-01T09:00:00Z"),
                                                                     ("remember", "Solo", "c", "2026-12-03T09:00:00Z")))]
    rows += [happened(100 + n, "digest", f"Muchos {n}", "r", f"2026-12-05T09:{n:02d}:00Z") for n in range(17)]
    g.sql(PEOPLE + linked(500) + linked(501) + insert("incident.event_decisions", *rows))
    g.run(["digest", "--until", "tomorrow"], 2), g.run(["digest", "--until", "2026-11-01T00:00:00Z"], 0)
    g.run(["digest", "--until", "2026-12-01T18:30:00.250000-05:00"], 0, TELEGRAM_TIMEZONE="America/Bogota"), g.run(["digest", "--until", "2026-12-01T12:00:00+00:00"], 0)
    g.run(["digest", "--until=2026-12-04T00:00+05:30"], 0, TELEGRAM_DIGEST_TIMEZONE="Asia/Kolkata"), g.run(["digest", "--until", "2026-12-06T00:00:00Z"], 0)
    g.sql("INSERT INTO incident.event_decisions (event_kind, event_id, title, occurred_at, decision, rule, reason, decided_at) SELECT 'change', 'recent' || n, 'Reciente', now(), 'digest', 'r', 'z', now() - n * interval '3 hours' FROM generate_series(1, 20) n")
    g.gateway(TELEGRAM_DIGEST_HOUR="0", TELEGRAM_DIGEST_TIMEZONE="America/Bogota", TELEGRAM_TIMEZONE="Asia/Kolkata")
    g.until("the daily digest is queued", lambda s: s.one("SELECT count(*) FROM incident.chat_outbox WHERE payload ->> 'timezone' = 'America/Bogota' AND (payload ->> 'until')::timestamptz > now() - interval '25 hours'") == "2")
    g.settle("digests")
    exact = "SELECT payload FROM incident.chat_outbox WHERE kind = 'daily_digest' ORDER BY message_id"
    g.compare("each digest's period", g.each(lambda s: s.one(exact)))
    g.stop()


GROUPS = {g.__name__: g for g in (messages, messages_in_bogota, decisions, failures, links, messages_in_kolkata, edits, digests)}


def run_group(name, ports):
    lines, g = [], Group(name, ports)
    try:
        GROUPS[name](g)
    except Exception as error:
        g.failures.append((f"stopped by {error!r}", traceback.format_exc().splitlines()[-8:]))
    finally:
        for side in g.sides:
            if side.process and side.process.poll() is None:
                side.stop()
            side.drop()
            side.log.close()
            if not g.failures:
                os.unlink(side.log.name)
    lines.append(f"{'FAIL' if g.failures else 'ok  '} chat {name}: {g.count} checks, {len(g.failures)} different")
    for title, found in g.failures:
        lines += [f"  {title}"] + [f"    {line[:400]}" for line in found[:10]]
    return not g.failures, "\n".join(lines)


if __name__ == "__main__":
    template()
    names = sys.argv[1:] or list(GROUPS)
    ports = [free_port() for _ in range(2 * len(names))]
    fakes = f"parity-chat-fakes-{os.getpid()}"
    subprocess.run(["docker", "run", "--rm", "-d", "--name", fakes, "--network", "host", "-v", f"{ROOT}/tests/fake_telegram.py:/fake/fake_telegram.py:ro", IMAGE, "python", "-c", FAKES, *map(str, ports)], check=True, capture_output=True)
    workers = [Worker("__import__('sre_agent.chat.telegram', fromlist=['main']).main()") for _ in range(2)]
    try:
        for port in ports:
            for _ in range(200):
                try:
                    Proxy.forward(port, "/_test/sent", None, "GET")
                    break
                except OSError:
                    time.sleep(0.1)
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            running = [pool.submit(run_group, name, ports[2 * n:2 * n + 2]) for n, name in enumerate(names)]
            for done in concurrent.futures.as_completed(running):
                print(done.result()[1], flush=True)
    finally:
        subprocess.run(["docker", "rm", "-f", fakes], capture_output=True)
        for worker in workers:
            worker.close()
    sys.exit(0 if all(done.result()[0] for done in running) else 1)
