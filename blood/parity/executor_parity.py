#!/usr/bin/env python3
"""Differential check of the Blood deploy-executor against the Python one.

Both run against twin in-process fakes of docker-socket-proxy, the demo's flag listener and the
change-event API; no request ever reaches a Docker daemon. After every step the answers, the calls
each fake received and the journal files must be equal, once generated values (execution and
request ids, instants, durations) are replaced by the order in which they first appear.

    python3 blood/parity/executor_parity.py      # exit 1 on a difference
"""
import concurrent.futures, copy, hashlib, hmac, http.client, http.server, json, os, re, shutil, subprocess, sys, tempfile, threading, time, traceback, urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parity import ENV, HEADERS, HERE, ROOT, UUID, difference, free_port

BINARY = os.environ.get("BLOOD_EXECUTOR", str(HERE.parent / "sre-executor"))
KEY = "parity-signing-key-0123456789abcdef-0123"
EXECUTION = re.compile(r"exe_[0-9a-f]{16}")
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}(Z|\+00:00)")
DURATION = re.compile(r'("duration_ms": ?)\d+')
COMPOSE = "com.docker.compose."
OWN = "0wn" + "c" * 61
CATALOG = """
schema_version: "v1"
defaults: {compose_project: self}
services:
  - {service: probe, image_repository: demo/probe, operations: [deployment.rollback, deployment.restart]}
  - {service: web, compose_service: webby, operations: [deployment.restart]}
  - {service: shop, compose_project: other, image_repository: demo/shop, operations: [deployment.rollback]}
  - service: checkout
    operations: [flag.set]
    flags: {paymentFailure: ["off", "10%"], missingFlag: ["off"]}
"""
CATALOGS = {
    "wrong version": "schema_version: v2\nservices: []\n", "a list": "- a\n", "not YAML": "a: [\n",
    "unknown operation": "schema_version: v1\nservices: [{service: a, operations: [exec]}]\n",
    "duplicate": "schema_version: v1\nservices: [{service: a}, {service: a}]\n",
    "rollback without images": "schema_version: v1\nservices: [{service: a, operations: [deployment.rollback]}]\n",
    "flags not offered": "schema_version: v1\nservices: [{service: a, flags: {f: [x]}}]\n",
    "flag.set without flags": "schema_version: v1\nservices: [{service: a, operations: [flag.set]}]\n",
    "bad variant": "schema_version: v1\nservices: [{service: a, operations: [flag.set], flags: {f: ['a b']}}]\n",
}


def container(cid, name, service, image, project="mine", **extra):
    labels = {COMPOSE + "project": project, COMPOSE + "service": service, COMPOSE + "image": f"sha256:{image}",
              "org.version": image.split(":")[-1], "own.label": "kept"}
    return {"Id": cid, "Name": "/" + name, "Image": f"sha256:{image}",
            "Config": {"Hostname": cid[:12], "Image": image, "Env": ["PATH=/bin", "MODE=live"], "Cmd": ["serve"], "User": "app",
                       "ExposedPorts": {"8080/tcp": {}}, "Entrypoint": None, "Labels": labels, "Healthcheck": {"Test": ["CMD", "true"]}},
            "HostConfig": {"Binds": ["/srv/a:/data:ro"], "Mounts": [{"Type": "volume", "Target": "/cache"}], "NetworkMode": "net", "NanoCpus": 500000000},
            "Mounts": [{"Type": "volume", "Name": "v1", "Destination": "/data", "RW": True}, {"Type": "volume", "Name": "v2", "Destination": "/state"},
                       {"Type": "volume", "Name": "v3", "Destination": "/ro", "RW": False}, {"Type": "bind", "Destination": "/x"}],
            "NetworkSettings": {"Networks": {"net": {"Aliases": [cid[:12], service], "IPAMConfig": {}, "Links": None, "DriverOpts": {"a": "ñ"}}, "bare": {}}},
            "State": {"Status": "running", "Running": True, "Health": {"Status": "healthy"}, "StartedAt": "2026-01-01T00:00:00.123456789Z"}} | extra


def world():
    containers = [container(OWN, "mine-exec-1", "deploy-executor", "mine-api:latest"),
                  container("a" * 64, "mine-probe-1", "probe", "demo/probe:1.1.0"),
                  container("b" * 64, "mine-webby-1", "webby", "mine-web:latest"),
                  container("d" * 64, "other-shop-1", "shop", "demo/shop:2.0.0", "other")]
    images = {}
    for ref in ("demo/probe:1.1.0", "demo/probe:1.0.0", "demo/probe:0.9.0", "demo/shop:2.0.0", "demo/shop:1.0.0", "mine-web:latest"):
        images[ref] = {"Id": f"sha256:{ref}", "RepoTags": [ref], "Config": {"Env": ["PATH=/bin"], "Cmd": ["serve"], "ExposedPorts": {"8080/tcp": {}},
                       "Labels": {"org.version": ref.split(":")[-1]}, "Healthcheck": {"Test": ["CMD", "true"]}}}
    images["demo/probe:0.9.0"]["RepoTags"] += ["demo/probe:old", "demo/other:9"]
    return {c["Id"]: c for c in containers}, images


class Fake:
    """docker-socket-proxy, the flag listener and `POST /v1/changes`, with scripted failures."""

    def __init__(self):
        self.lock = threading.RLock()
        self.reset()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            log_message = lambda *_: None

            def answer(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path, _, query = self.path.partition("?")
                status, body, kind = fake.serve(self.command, urllib.parse.unquote(path), dict(urllib.parse.parse_qsl(query, keep_blank_values=True)),
                                                json.loads(raw) if raw else None, self.headers.get("Authorization"))
                if status == "drop":
                    self.connection.shutdown(2)
                    self.close_connection = True
                    return
                data = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
                self.send_response(status)
                if status not in (204, 304):
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if status not in (204, 304):
                    self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = answer

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads, request_queue_size = True, 64
            handle_error = lambda *_: None

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reset(self):
        with self.lock:
            (self.containers, self.images), self.calls, self.made = world(), [], 0
            self.flags = {"paymentFailure": "50%", "loadGenerator": "on"}
            self.script = {}  # "METHOD /path" -> list of (status, body[, content type]), the last one repeats
            self.delay, self.health = {}, "healthy"

    def serve(self, method, path, query, body, authorization):
        call = f"{method} {path}"
        with self.lock:
            if "filters" in query:
                query["filters"] = json.loads(query["filters"])
            self.calls.append([call, query, body] + ([authorization] if authorization else []))
            planned, pause = self.script.get(call), self.delay.get(call, 0)
        time.sleep(pause)
        with self.lock:
            if planned:
                step = planned.pop(0) if len(planned) > 1 else planned[0]
                if step is not None:
                    return (*step, "application/json")[:3]
            found = self.act(method, path, query, body)
            return found if len(found) == 3 else (*found, "application/json")

    def act(self, method, path, query, body):
        if path == "/_ping":
            return 200, b"OK", "text/plain"
        if path == "/listener/flags":
            return 200, {"flags": self.flags}
        if path.startswith("/listener/flags/"):
            self.flags[path.rsplit("/", 1)[1]] = body["variant"]
            return 200, {"variant": body["variant"]}
        if path == "/v1/changes":
            return 201, {}
        if path == "/containers/json":
            wanted = query["filters"]["label"]
            rows = [c for c in self.containers.values() if all(f"{k}" in [f"{a}={b}" for a, b in c["Config"]["Labels"].items()] for k in wanted)]
            return 200, [{"Id": c["Id"], "Labels": c["Config"]["Labels"]} for c in rows]
        if path == "/images/json":
            repository = query["filters"]["reference"][0]
            return 200, [i for r, i in self.images.items() if r.startswith(repository + ":")] + [{"Id": "x", "RepoTags": None}]
        if path == "/containers/create":
            self.made += 1
            cid = f"{self.made:x}".rjust(64, "e")
            state = {"Status": "created", "Running": False, "StartedAt": "0001-01-01T00:00:00Z"}
            self.containers[cid] = {**container(cid, query["name"], "x", body["Image"]), "Config": {k: v for k, v in body.items() if k not in ("HostConfig", "NetworkingConfig")},
                                    "HostConfig": body["HostConfig"], "Image": self.images[body["Image"]]["Id"], "State": state}
            return 201, {"Id": cid, "Warnings": []}
        family, rest = path.strip("/").split("/", 1)
        if family == "images":
            image = self.images.get(rest.removesuffix("/json")) or next((i for i in self.images.values() if i["Id"] == rest.removesuffix("/json")), None)
            return (200, image) if image else (404, {"message": "no such image"})
        cid, _, verb = rest.partition("/")
        found = self.containers.get(cid)
        if found is None:
            return 404, {"message": "no such container"}
        if verb == "json":
            return 200, found
        if method == "DELETE":
            del self.containers[cid]
        elif verb == "rename":
            found["Name"] = "/" + query["name"]
        elif verb == "stop":
            found["State"] |= {"Status": "exited", "Running": False}
        else:
            found["State"] |= {"Status": "running", "Running": True, "Health": {"Status": self.health}, "StartedAt": "2026-02-02T00:00:00Z"}
        return 204, None


class Side:
    def __init__(self, kind, home):
        self.kind, self.home, self.fake, self.seen, self.process = kind, home / kind, Fake(), {}, None
        self.home.mkdir()

    def journal(self):
        return self.home / "state" / "executions.jsonl"

    def start(self, settings, catalog, wait=True):
        self.port = free_port()
        base = f"http://127.0.0.1:{self.fake.port}"
        path = self.home / "catalog.yaml"
        path.write_text(catalog)
        env = {"DOCKER_API_URL": base + "/", "HOSTNAME": OWN, "DEPLOY_EXECUTOR_SIGNING_KEY": KEY, "DEPLOY_EXECUTOR_SETTLE_SECONDS": "1.2",
               "DEPLOY_EXECUTOR_FLAGS_URL": base + "/listener", "DEPLOY_EXECUTOR_FLAGS_TOKEN": "flag-token",
               "DEPLOY_EXECUTOR_CHANGES_URL": base + "/", "DEPLOY_EXECUTOR_CHANGES_API_KEY": "sre_changes",
               "DEPLOY_EXECUTOR_CATALOG": str(path), "DEPLOY_EXECUTOR_JOURNAL": str(self.journal())}
        env = {k: v for k, v in (env | settings).items() if v is not None}
        self.log = open(self.home / "log", "a")
        if self.kind == "python":
            self.name = f"parity-executor-{os.getpid()}-{self.port}"
            flags = [part for k, v in env.items() for part in ("-e", f"{k}={v}")]
            command = ["docker", "run", "--rm", "--name", self.name, "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}", "-v", f"{self.home}:{self.home}", *flags,
                       f"{ENV['COMPOSE_PROJECT_NAME']}-api", "uvicorn", "sre_agent.executor.app:app", "--host", "127.0.0.1", "--port", str(self.port)]
            self.process = subprocess.Popen(command, stdout=self.log, stderr=self.log)
        else:
            self.process = subprocess.Popen([BINARY], env=env | {"PORT": str(self.port), "PATH": os.environ["PATH"]}, stdout=self.log, stderr=self.log)
        if not wait:
            return self.process.wait(30) != 0
        for _ in range(300):
            try:
                if self.send("GET", "/health/live")[0] == 200:
                    return True
            except OSError:
                time.sleep(0.1)
            if self.process.poll() is not None:
                break
        raise SystemExit(f"{self.kind} executor did not start; see {self.home / 'log'}")

    def stop(self):
        if self.process and self.process.poll() is None:
            if self.kind == "python":
                # Every record is on disk or written by then, so nothing is lost by not waiting for uvicorn.
                subprocess.run(["docker", "kill", self.name], capture_output=True)
            else:
                self.process.terminate()
            self.process.wait(20)

    def send(self, method, path, data=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        connection.request(method, path, data, headers or {})
        answer = connection.getresponse()
        raw = answer.read()
        shown = {h: answer.getheader(h).split(";")[0] for h in HEADERS if answer.getheader(h)}
        connection.close()
        try:
            return [answer.status, shown, json.loads(raw) if raw else None]
        except ValueError:
            return [answer.status, shown, raw.decode()]

    def normal(self, value):
        """The text of `value` with generated values replaced by the order they appeared in."""
        shown = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)).replace(str(self.home), "<home>")
        named = lambda label: lambda m: self.seen.setdefault(m.group(0), f"<{label}{sum(v.startswith('<' + label) for v in self.seen.values())}>")
        shown = DURATION.sub(r'\1"<n>"', STAMP.sub(r"<at>\1", EXECUTION.sub(named("exe"), UUID.sub("<id>", shown))))
        return shown if isinstance(value, str) else json.loads(shown)

    def evidence(self):
        with self.fake.lock:
            calls, self.fake.calls = self.fake.calls, []
        path = self.journal()
        lines = path.read_text().split("\n") if path.is_file() and not path.is_symlink() else []
        left = sorted(p.name for p in path.parent.iterdir()) if path.parent.is_dir() else None
        return {"calls": self.normal(calls), "journal": [self.normal(line) for line in lines], "files": left}


class Check:
    def __init__(self, home):
        self.sides = [Side("python", home), Side("blood", home)]
        self.pool, self.count, self.failures, self.keys, self.running = concurrent.futures.ThreadPoolExecutor(16), 0, [], 0, False

    def each(self, action):
        return list(self.pool.map(action, self.sides))

    def compare(self, name, values, extra=()):
        found = difference(*values) + list(extra)
        if found:
            self.failures.append((f"{self.count}. {name}", found))

    def boot(self, name, change=None, catalog=CATALOG, fresh=False, **settings):
        """Restart both executors, after `change` edited each side's files."""
        self.stop()
        for side in self.sides:
            side.fake.reset()
            if fresh and side.journal().parent.exists():
                shutil.rmtree(side.journal().parent)
            if change:
                change(side)
        self.running = True
        self.each(lambda s: s.start(settings, catalog))
        self.count += 1
        self.compare(f"start: {name}", [s.evidence() for s in self.sides])
        self.ask("GET", "/health/ready", name=name)

    def stop(self):
        if self.running:
            self.each(lambda s: s.stop())
        self.running = False

    def ask(self, method, path, status=None, data=None, headers=None, name=""):
        self.count += 1
        answers = self.each(lambda s: s.send(method, path, data, headers(s) if callable(headers) else headers))
        time.sleep(0.02)
        self.check(f"{method} {path} {name}", answers, status)
        return answers

    def check(self, name, answers, status):
        extra = [f"the case expects {status}, python answered {answers[0]}"] if status and answers[0][0] != status else []
        self.compare(name, [{"answer": s.normal(a), **s.evidence()} for s, a in zip(self.sides, answers)], extra)

    def signed(self, operation, body, key=None, at=None, secret=KEY, path=None, **wrong):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        if key is None:
            self.keys += 1
            key = f"parity-key-{self.keys:08d}"
        at = str(int(time.time())) if at is None else at
        path = path or f"/v1/operations/{operation}"
        message = "\n".join(("POST", urllib.parse.unquote(path), key, hashlib.sha256(wrong.get("covers", data)).hexdigest(), at)).encode()
        headers = {"Idempotency-Key": key, "X-Executor-Timestamp": at, "X-Executor-Signature": "v1=" + hmac.new(secret.encode(), message, "sha256").hexdigest()}
        return path, data, {k: v for k, v in headers.items() if k not in wrong.get("without", ()) and v}

    def run(self, status, operation, body, name="", **rest):
        path, data, headers = self.signed(operation, body, **rest)
        self.ask("POST", path, status, data, headers, name)
        return rest.get("key") or headers.get("Idempotency-Key")

    def plan(self, **script):
        for side in self.sides:
            with side.fake.lock:
                for name, value in script.items():
                    setattr(side.fake, name, copy.deepcopy(value))

    def world(self, change=None, **script):
        """A fresh daemon on both sides, then `change` and the scripted answers."""
        for side in self.sides:
            side.fake.reset()
            if change:
                change(side.fake)
        self.plan(**script)


ROLL, RESTART, FLAG = "deployment.rollback", "deployment.restart", "flag.set"
A, B, NEW = "a" * 64, "b" * 64, "1".rjust(64, "e")
PROBE, TARGET, OFF = {"service": "probe"}, {"service": "probe", "to_tag": "1.0.0"}, {"service": "checkout", "flag": "paymentFailure", "variant": "off"}


def reads(c):
    for method, path, status in (("GET", "/health/live", 200), ("HEAD", "/health/live", 405), ("HEAD", "/v1/catalog", 405), ("GET", "/nope", 404), ("POST", "/v1/catalog", 405),
                                 ("GET", "/v1/operations/flag.set", 405), ("DELETE", "/health/ready", 405), ("GET", "/v1/catalog", 200), ("GET", "/v1/executions", 200),
                                 ("GET", "/v1/services/probe", 200), ("GET", "/v1/services/web", 200), ("GET", "/v1/services/shop", 200), ("GET", "/v1/services/checkout", 200),
                                 ("GET", "/v1/services/absent", 404), ("GET", "/v1/services/%70robe", 200), ("GET", "/v1/services/a%20%C3%B1", 404), ("GET", "/v1/services/a%2Fb", 404)):
        c.ask(method, path, status)
    listing, inspect, tags = "GET /containers/json", f"GET /containers/{A}/json", "GET /images/json"
    for name, status, script in (
            ("daemon failed", 503, {listing: [(500, {})]}), ("proxy refused", 502, {listing: [(403, b"no", "text/plain")]}), ("redirect", 502, {listing: [(302, None)]}),
            ("closed", 503, {listing: [("drop", None)]}), ("not JSON", 502, {listing: [(200, b"{oops")]}), ("text", 409, {listing: [(200, b"[]", "text/plain")]}),
            ("an object", 409, {listing: [(200, {"a": 1})]}), ("gone meanwhile", 500, {inspect: [(404, {})]}), ("inspect is a list", 500, {inspect: [(200, [])]}),
            ("inspect is empty", 500, {inspect: [(200, {})]}), ("tags failed", 503, {tags: [(502, {})]}), ("no images", 200, {tags: [(200, b"null")]}),
            ("no health", 200, {inspect: [(200, {"Id": "x", "Name": "//n", "Config": {"Image": "i"}, "State": None})]}),
            ("health is text", 200, {inspect: [(200, {"Id": "x", "Name": "n", "Config": {"Image": "i"}, "State": {"Health": "odd", "Status": "paused"}})]})):
        c.world(script=script)
        c.ask("GET", "/v1/services/probe", status, name=name)
    c.world(lambda f: f.containers.pop(A))
    c.ask("GET", "/v1/services/probe", 409, name="no container")
    c.world(lambda f: f.containers.update({"f" * 64: container("f" * 64, "mine-probe-2", "probe", "demo/probe:1.1.0")}))
    c.ask("GET", "/v1/services/probe", 409, name="two containers")
    c.run(409, RESTART, PROBE, "two containers")
    c.world(lambda f: (f.containers.update({"f" * 64: container("f" * 64, "mine-probe-run", "probe", "demo/probe:1.1.0")}),
                       f.containers["f" * 64]["Config"]["Labels"].update({COMPOSE + "oneoff": "True"})))
    c.ask("GET", "/v1/services/probe", 200, name="a one-off container does not count")
    for name, plan in (("ping failed", {"GET /_ping": [(500, b"")]}), ("ping missing", {"GET /_ping": [(404, b"")]}), ("listener refused", {"GET /listener/flags": [(401, {})]}),
                       ("listener garbage", {"GET /listener/flags": [(200, b"{")]}), ("listener without flags", {"GET /listener/flags": [(200, {})]}), ("listener closed", {"GET /listener/flags": [("drop", None)]})):
        c.world(script=plan)
        c.ask("GET", "/health/ready", 503, name=name)
        if "listener" in name:
            c.ask("GET", "/v1/services/checkout", name=name)
    c.world()


def refusals(c):
    body = json.dumps(PROBE).encode()
    for name, rest in (("no timestamp", {"without": ["X-Executor-Timestamp"]}), ("no signature", {"without": ["X-Executor-Signature"]}), ("old", {"at": "1000"}),
                       ("future", {"at": str(int(time.time()) + 900)}), ("huge timestamp", {"at": "9" * 40}), ("not a number", {"at": "12a"}), ("negative", {"at": "-5"}),
                       ("other secret", {"secret": "x" * 40}), ("tampered", {"covers": b"{}"}), ("unknown operation unsigned", {"at": "1"})):
        c.run(401, RESTART if "unknown" not in name else "exec", body, name, **rest)
    path, data, headers = c.signed(RESTART, body)
    c.ask("POST", path, 401, data, headers | {"Idempotency-Key": "another-key-0000000001"}, "signature of another key")
    c.run(404, "container.exec", PROBE), c.run(404, "a b", PROBE, path="/v1/operations/a%20b")
    c.run(400, RESTART, PROBE, "short key", key="short"), c.run(400, RESTART, PROBE, "long key", key="k" * 129), c.run(400, RESTART, PROBE, "no key", key="")
    c.run(400, RESTART, b"{not json", "the key is read before the body", key="short")
    for operation, bad in ((RESTART, b""), (RESTART, b"{not json"), (RESTART, b"\xff\xfe"), (RESTART, []), (RESTART, None), (RESTART, "probe"), (RESTART, {}), (RESTART, {"service": 5}), (RESTART, {"service": None}),
                           (RESTART, {"service": "Probe"}), (RESTART, {"service": "probe\n"}), (RESTART, {"service": "a" * 64}), (RESTART, PROBE | {"force": True, "b": 1}), (ROLL, []), (ROLL, PROBE),
                           (ROLL, {"to_tag": "1.0.0"}), (ROLL, {"service": "", "to_tag": "demo/probe:1.0.0", "x": 1}), (ROLL, PROBE | {"to_tag": "-a"}), (ROLL, PROBE | {"to_tag": "a" * 129}), (ROLL, PROBE | {"to_tag": 1.0}),
                           (FLAG, []), (FLAG, {"service": "checkout"}), (FLAG, OFF | {"flag": "9x"}), (FLAG, OFF | {"variant": "a b"}), (FLAG, OFF | {"variant": "x" * 33}), (FLAG, OFF | {"flag": ["a"]})):
        c.run(422, operation, bad, repr(bad)[:40])
    c.run(404, RESTART, {"service": "absent"}), c.run(404, ROLL, {"service": "web", "to_tag": "1"}), c.run(404, FLAG, OFF | {"service": "probe"}), c.run(404, RESTART, {"service": "checkout"})


def restarts(c):
    c.world()
    key = c.run(200, RESTART, PROBE, "restarted")
    c.run(200, RESTART, PROBE, "replay", key=key)
    c.run(409, RESTART, {"service": "web"}, "same key, other payload", key=key)
    c.run(200, ROLL, TARGET, "the key of another operation is another binding", key=key)
    c.world()
    c.run(200, RESTART, b'{ "service":"other", "service": "web" }', "the last of a repeated member counts", path="/v1/operations/deployment%2Erestart")
    call, inspect = f"POST /containers/{A}/restart", f"GET /containers/{A}/json"
    for name, status, script, health in (
            ("unhealthy", 502, {}, "starting"), ("daemon failed", 503, {call: [(500, {})]}, "healthy"), ("refused", 502, {call: [(403, {})]}, "healthy"), ("closed", 503, {call: [("drop", None)]}, "healthy"),
            ("already gone", 500, {call: [(404, {})]}, "healthy"), ("exited", 502, {inspect: [None, (200, {"State": {"Status": "exited", "Running": False}})]}, "healthy"),
            ("odd view", 500, {inspect: [None, (200, {"State": {"Running": True}})]}, "healthy"), ("failed before anything ran", 503, {inspect: [(500, {})]}, "healthy")):
        c.world(script=script, health=health)
        key = c.run(status, RESTART, PROBE, name)
        c.world()
        c.run(None, RESTART, PROBE, f"{name}, replayed", key=key)
    c.ask("GET", "/v1/executions", 200)


def rollbacks(c):
    c.world()
    key = c.run(200, ROLL, TARGET, "rolled back")
    time.sleep(0.3)
    c.ask("GET", "/v1/services/probe", 200, name="the change event went out after the answer")
    c.run(200, ROLL, TARGET, "replay", key=key), c.run(200, ROLL, TARGET, "already there"), c.run(409, ROLL, TARGET | {"to_tag": "0.9.0"}, "conflict", key=key)
    c.world()
    key = c.run(422, ROLL, TARGET | {"to_tag": "7.7.7"}, "unknown tag")
    c.run(200, ROLL, TARGET, "a refusal left the key free", key=key)
    c.world(lambda f: f.containers["d" * 64]["State"].update(Running=False, Status="exited"))
    c.run(200, ROLL, {"service": "shop", "to_tag": "2.0.0"}, "same image, not running")
    bare = lambda f: (f.containers[A].update(Mounts=None, HostConfig={"Binds": None}, NetworkSettings={"Networks": None}), f.containers[A]["Config"].update(Env=None, Labels={COMPOSE + "project": "mine", COMPOSE + "service": "probe"}),
                      f.images["demo/probe:1.1.0"].update(Config=None))
    c.world(bare)
    c.run(200, ROLL, TARGET, "a bare container")
    create, start, stop, remove = "POST /containers/create", f"POST /containers/{NEW}/start", f"POST /containers/{A}/stop", f"DELETE /containers/{A}"
    for name, status, change, script, health in (
            ("create failed", 503, None, {create: [(500, {})]}, "healthy"), ("create conflict", 502, None, {create: [(409, {})]}, "healthy"), ("create not found", 500, None, {create: [(404, {})]}, "healthy"),
            ("create without id", 500, None, {create: [(201, {})]}, "healthy"), ("start failed", 502, None, {start: [(500, {})]}, "healthy"), ("start not found", 502, None, {start: [(404, {})]}, "healthy"),
            ("already stopped", 200, None, {stop: [(304, None)]}, "healthy"), ("stop refused, recovery too", 502, None, {stop: [(403, {})], f"DELETE /containers/{NEW}": [(500, {})], f"POST /containers/{A}/start": [("drop", None)]}, "healthy"),
            ("never healthy", 502, None, {}, "unhealthy"), ("old one stays", 503, None, {remove: [(500, {})]}, "healthy"), ("old one is gone", 500, None, {remove: [(404, {})]}, "healthy"),
            ("old image gone", 500, None, {"GET /images/sha256:demo/probe:1.1.0/json": [(404, {})]}, "healthy"), ("mount without target", 500, lambda f: f.containers[A]["HostConfig"].update(Mounts=[{}]), {}, "healthy"),
            ("change event refused", 200, None, {"POST /v1/changes": [(403, {})]}, "healthy"), ("change event lost", 200, None, {"POST /v1/changes": [("drop", None)]}, "healthy")):
        c.world(change, script=script, health=health)
        key = c.run(status, ROLL, TARGET, name)
        time.sleep(0.2)
        c.world()
        c.run(None, ROLL, TARGET, f"{name}, replayed", key=key)


def flags(c):
    c.world()
    key = c.run(200, FLAG, OFF, "set")
    c.run(200, FLAG, OFF, "replay", key=key), c.run(200, FLAG, OFF, "already off")
    c.run(422, FLAG, OFF | {"variant": "on"}, "variant not allowed"), c.run(422, FLAG, OFF | {"flag": "loadGenerator"}, "flag not allowed"), c.run(422, FLAG, OFF | {"flag": "missingFlag"}, "not offered")
    c.world(flags={"paymentFailure": True, "x": None})
    c.run(200, FLAG, OFF, "a variant that is not text")
    put = "PUT /listener/flags/paymentFailure"
    for name, status, script in (("refused", 502, {put: [(403, {})]}), ("closed", 503, {put: [("drop", None)]}), ("garbage", 500, {put: [(200, b"x")]}), ("no variant", 500, {put: [(200, {})]}),
                                 ("listener down before", 503, {"GET /listener/flags": [("drop", None)]}), ("listener refused before", 502, {"GET /listener/flags": [(500, {})]})):
        c.world(script=script)
        key = c.run(status, FLAG, OFF, name)
        c.world()
        c.run(None, FLAG, OFF, f"{name}, replayed", key=key)


def together(c):
    """Double submissions and one service's queue, compared as sets because their order is free."""
    for name, bodies, keys in (("one key twice", [PROBE, PROBE], ["parity-double-0000001"] * 2), ("one service, two keys", [PROBE, PROBE], ["parity-queue-00000001", "parity-queue-00000002"]),
                               ("two services", [PROBE, {"service": "web"}], ["parity-apart-00000001", "parity-apart-00000002"])):
        c.world(delay={f"POST /containers/{A}/restart": 0.5, f"POST /containers/{B}/restart": 0.5})
        c.count += 1
        def race(side):
            began = time.monotonic()
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                got = list(pool.map(lambda r: side.send("POST", r[0], r[1], r[2]), [c.signed(RESTART, b, key=k) for b, k in zip(bodies, keys)]))
            side.seen = {}
            shown = [[a[0], a[2].get("replayed"), a[2].get("service"), a[2].get("outcome")] for a in got]
            calls = [x[0] for x in side.evidence()["calls"]]
            return {"answers": sorted(shown, key=str), "calls": calls if name != "two services" else sorted(calls), "waited": time.monotonic() - began > 0.95}
        c.compare(name, c.each(race))
        for side in c.sides:
            side.seen = {}


def torn(c, half):
    c.boot("empty state", fresh=True)
    first, second = c.run(200, RESTART, PROBE, key="parity-kept-000000001"), c.run(200, ROLL, TARGET, key="parity-kept-000000002")
    c.stop()
    kept = {side.kind: side.journal().read_bytes() for side in c.sides}
    lines = {kind: raw.splitlines(keepends=True) for kind, raw in kept.items()}
    def cut(at, marker):
        return lambda s: b"".join(lines[s.kind][:at]) + lines[s.kind][at][:lines[s.kind][at].index(marker) + 1]
    cases = {
        "cut result": cut(3, b',"status"'), "cut intent": cut(2, b',"requested_at"'), "cut parameters": cut(2, b'0"},"req'), "cut before the binding ends": cut(2, b'","payload'), "cut at once": cut(2, b'"kind"'),
        "only a cut line": cut(0, b',"service"'), "no last newline": lambda s: kept[s.kind].rstrip(b"\n"), "blank lines": lambda s: kept[s.kind].replace(b"\n", b"\n \r\n") + b"\n\n",
        "bytes that are not text": lambda s: kept[s.kind] + b'{"binding":"\xff\xc3("',
        "damaged middle": lambda s: lines[s.kind][0] + b"{oops\n" + lines[s.kind][1], "damaged middle and tail": lambda s: b"{oops\n" + lines[s.kind][0] + b'{"kind":"in',
        "not a record": lambda s: lines[s.kind][0] + b"[1]\n" + lines[s.kind][1], "last is not a record": lambda s: kept[s.kind] + b"7\n", "no kind": lambda s: b'{"binding":"x"}\n', "no binding": lambda s: b'{"kind":"intent"}\n',
        "no response": lambda s: b'{"kind":"result","binding":"x","status":200}\n', "a truncated record": lambda s: b'{"kind":"truncated","fragment":"x","recovered_at":"y"}\n' + kept[s.kind], "empty": lambda s: b"",
    }
    for name, content in list(cases.items())[half::2]:
        def put(side):
            shutil.rmtree(side.journal().parent)
            side.journal().parent.mkdir()
            side.journal().write_bytes(content(side))
            side.seen = {}
        c.boot(name, put)
        c.ask("GET", "/v1/executions", 200, name=name)
        c.run(None, RESTART, PROBE, name, key=first), c.run(None, ROLL, TARGET, name, key=second), c.run(None, RESTART, {"service": "web"}, name)


def torn_early(c):
    torn(c, 0)


def torn_late(c):
    torn(c, 1)


def journals(c):
    c.boot("empty state", fresh=True)
    key = c.run(200, ROLL, TARGET)
    c.boot("the keys outlive a restart")
    c.ask("GET", "/v1/executions", 200), c.run(200, ROLL, TARGET, "replay", key=key)
    def unwritable(side):
        shutil.rmtree(side.journal().parent)
        side.journal().parent.mkdir(mode=0o555)
    def a_file(side):
        side.journal().parent.chmod(0o755)
        shutil.rmtree(side.journal().parent)
        side.journal().parent.write_text("")
    def a_directory(side):
        side.journal().parent.unlink()
        side.journal().mkdir(parents=True)
    for name, change in (("unwritable directory", unwritable), ("the directory is a file", a_file), ("the journal is a directory", a_directory)):
        c.boot(name, change)
        for side in c.sides:
            side.seen = {}
        c.run(503, RESTART, PROBE, name)
    c.boot("append", fresh=True)
    c.each(lambda s: s.journal().mkdir())
    key = c.run(503, RESTART, PROBE, "the journal became a directory")
    c.each(lambda s: s.journal().rmdir())
    c.run(200, RESTART, PROBE, "nothing ran, so the key is free", key=key)
    c.each(lambda s: (s.journal().unlink(), s.journal().symlink_to("/dev/full")))
    c.run(503, RESTART, PROBE, "the disk is full")
    for side in c.sides:
        side.fake.delay = {f"POST /containers/{A}/restart": 1}
        side.journal().unlink()
    def lose(side):
        time.sleep(0.5)
        side.journal().unlink()
        side.journal().mkdir()
    losing = [c.pool.submit(lose, s) for s in c.sides]
    key = c.run(503, RESTART, PROBE, "the result was lost")
    [f.result() for f in losing]
    c.run(409, RESTART, PROBE, "and its key reads as unknown", key=key)


def settings(c):
    c.boot("no signing key", fresh=True, DEPLOY_EXECUTOR_SIGNING_KEY=None)
    c.run(503, RESTART, PROBE)
    c.boot("a placeholder key", DEPLOY_EXECUTOR_SIGNING_KEY="<" + KEY + ">")
    c.boot("no own container, no listener, no changes", HOSTNAME="", DEPLOY_EXECUTOR_FLAGS_URL=None, DEPLOY_EXECUTOR_CHANGES_API_KEY=None)
    c.run(409, RESTART, PROBE), c.run(200, ROLL, {"service": "shop", "to_tag": "1.0.0"}), c.run(503, FLAG, OFF), c.ask("GET", "/v1/services/checkout", 503)
    c.boot("an own container that is gone", HOSTNAME="gone")
    c.run(500, RESTART, PROBE)
    for name in ("catalog.v1.yaml", "catalog.otel-aws.v1.yaml"):
        c.boot(name, catalog=(ROOT / "agent/executor" / name).read_text(), DEPLOY_EXECUTOR_SIGNATURE_WINDOW_SECONDS="5")
        c.ask("GET", "/v1/catalog", 200)
        c.run(401, RESTART, PROBE, "outside a short window", at=str(int(time.time()) - 60))
    c.boot("an empty catalog", catalog="schema_version: v1\nservices:\n")
    c.boot("plain booleans are not variants", catalog="schema_version: v1\nservices: [{service: a, operations: [flag.set], flags: {f: [off, 10]}}]\n")
    c.ask("GET", "/v1/catalog", 200)
    c.stop()
    for name, catalog in CATALOGS.items():
        c.count += 1
        c.compare(f"catalog refused: {name}", c.each(lambda s: s.start({}, catalog, wait=False)), [])


def timeouts(c):
    c.boot("a slow daemon", fresh=True)
    c.world(delay={f"POST /containers/{A}/restart": 33})
    key = c.run(504, RESTART, PROBE, "the daemon did not answer in time")
    c.world()
    c.run(504, RESTART, PROBE, "replayed", key=key)


# Groups share nothing, so they run at the same time, each with its own fakes, ports and files.
GROUPS = [[timeouts], [torn_early], [torn_late], [settings], [restarts, rollbacks, flags, together], [journals], [reads, refusals]]


def run_group(parts):
    home, lines, good = Path(tempfile.mkdtemp(prefix="executor-parity-", dir=Path.home() / ".cache")), [], False
    c = Check(home)
    try:
        if parts[0] not in (journals, torn_early, torn_late, settings, timeouts):
            c.boot("defaults", fresh=True)
        for part in parts:
            before, count = len(c.failures), c.count
            part(c)
            found = c.failures[before:]
            lines.append(f"{'FAIL' if found else 'ok  '} executor {part.__name__}: {c.count - count} steps, {len(found)} different")
            for title, differences in found:
                lines += [f"  {title}"] + [f"    {line[:300]}" for line in differences[:10]]
        good = not c.failures
    except (Exception, SystemExit) as error:
        lines += [f"FAIL executor {'+'.join(p.__name__ for p in parts)}: stopped by {error!r}"] + traceback.format_exc().splitlines()[-6:]
    finally:
        c.stop()
        if good:
            shutil.rmtree(home, ignore_errors=True)
        else:
            lines.append(f"  logs and journals: {home}")
    return good, "\n".join(lines)


def main():
    groups = [[p for p in group if not sys.argv[1:] or p.__name__ in sys.argv[1:]] for group in GROUPS]
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        results = list(pool.map(run_group, [g for g in groups if g]))
    print("\n".join(text for _, text in results))
    sys.exit(0 if all(good for good, _ in results) else 1)


if __name__ == "__main__":
    main()
