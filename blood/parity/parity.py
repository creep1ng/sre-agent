#!/usr/bin/env python3
"""Differential check of the Blood backend against the Python one.

Each case file under `cases/` is a list of steps. Every step is sent to both backends, which run
on twin databases cloned from one seeded snapshot. The answers (status, contract headers, body)
and, at the end, the rows of every table must be equal once generated values (UUIDs, instants,
issued keys, latencies) are replaced by the order in which they first appear.

    python3 blood/parity/parity.py [case ...]      # all cases by default; exit 1 on a difference
"""
import concurrent.futures, hmac, http.client, importlib.util, json, os, re, socket, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("SRE_ROOT", HERE.parents[1]))
BINARY = os.environ.get("BLOOD_BINARY", str(HERE.parent / "sre-agent"))
HEADERS = ("content-type", "www-authenticate", "retry-after", "cache-control", "allow")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|(?<=resp_)[0-9a-f]{32}|\b[0-9a-f]{32}\b|\b(?:run|evt|dec|snap|apr|pm|chg|mem|mit|hyp|ev|turn|task)_[0-9a-f]{16}\b")
ELAPSED = re.compile(r'(?<="seconds_since_execution": )\d+')
INSTANT = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d(?::\d\d)?)")
# An issued key, or its 16-character prefix; a seeded prefix is shorter and compared as it is.
KEY = re.compile(r"sre_[A-Za-z0-9_-]{24,128}|\bsre_[A-Za-z0-9_-]{12}(?![A-Za-z0-9_-])")


def env_file():
    values = {}
    for name in (".env", ".env.worktree"):
        for line in (ROOT / name).read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip()
    return values


ENV = env_file()
DB = subprocess.run(["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={ENV['COMPOSE_PROJECT_NAME']}",
                     "--filter", "label=com.docker.compose.service=db"], capture_output=True, text=True, check=True).stdout.strip()


def psql(database, sql, check=True):
    done = subprocess.run(["docker", "exec", "-i", DB, "psql", "-U", ENV["POSTGRES_USER"], "-d", database, "-v", "ON_ERROR_STOP=1", "-qAt"],
                          input=sql, capture_output=True, text=True)
    if check and done.returncode:
        raise SystemExit(f"psql {database}: {done.stderr.strip()}")
    return done.stdout


def dsn(database, scheme="postgresql", query=""):
    return f"{scheme}://{ENV['POSTGRES_USER']}:{ENV['POSTGRES_PASSWORD']}@127.0.0.1:{ENV['POSTGRES_PORT']}/{database}{query}"


def snapshot():
    """The seeded database, copied once so runs never touch the Compose stack's own rows."""
    if "parity_seed" in psql("postgres", "SELECT datname FROM pg_database"):
        return
    psql("postgres", "CREATE DATABASE parity_seed")
    subprocess.run(["docker", "exec", DB, "sh", "-c", f"pg_dump -U {ENV['POSTGRES_USER']} {ENV['POSTGRES_DB']} | psql -q -U {ENV['POSTGRES_USER']} -d parity_seed"],
                   check=True, stdout=subprocess.DEVNULL)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Backend:
    runs = {}  # random run ids that a stored reference covers, by the reference; `rows` fills it

    def __init__(self, kind, name, extra):
        self.kind, self.database, self.port, self.seen = kind, f"parity_{kind}_{name}_{os.getpid()}", free_port(), {}
        self.runs = {}
        psql("postgres", f"DROP DATABASE IF EXISTS {self.database} WITH (FORCE); ")
        psql("postgres", f"CREATE DATABASE {self.database} TEMPLATE parity_seed")
        keep = ("AUDIT_HMAC_KEY", "ALERT_INTAKE_GRAFANA_SECRET", "DEPLOY_EXECUTOR_SIGNING_KEY")
        env = {k: ENV[k] for k in keep if ENV.get(k)} | extra
        if kind == "python":
            env["DATABASE_URL"] = dsn(self.database)
            flags = [part for k, v in env.items() for part in ("-e", f"{k}={v}")]
            self.container = subprocess.run(
                ["docker", "run", "--rm", "-d", "--network", "host", *flags, f"{ENV['COMPOSE_PROJECT_NAME']}-api",
                 "uvicorn", "sre_agent.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
                capture_output=True, text=True, check=True).stdout.strip()
        else:
            env |= {"DATABASE_URL": dsn(self.database, "postgres", "?sslmode=disable"), "PORT": str(self.port),
                    "AGENT_DIR": str(ROOT / "agent"), "OPENAPI_FILE": str(HERE.parent / "contract/openapi.json"), "PATH": os.environ["PATH"]}
            self.log = open(f"/tmp/parity-{name}-{os.getpid()}.log", "w")
            self.process = subprocess.Popen([BINARY], env=env, stdout=self.log, stderr=self.log)
        for _ in range(200):
            try:
                if self.send("GET", "/health/ready")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.1)
        self.stop()
        raise SystemExit(f"{kind} backend did not become ready")

    def send(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        if data is not None:
            headers = {"Content-Type": "application/json"} | (headers or {})
        connection.request(method, path, data, headers or {})
        answer = connection.getresponse()
        raw = answer.read()
        shown = {h: answer.getheader(h) for h in HEADERS if answer.getheader(h)}
        if "content-type" in shown:
            shown["content-type"] = shown["content-type"].split(";")[0]
        connection.close()
        try:
            return answer.status, shown, json.loads(raw) if raw else None
        except ValueError:
            return answer.status, shown, raw.decode(errors="replace")

    def stop(self):
        if self.kind == "python":
            subprocess.run(["docker", "rm", "-f", self.container], capture_output=True)
        else:
            self.process.terminate()
            self.process.wait(10)

    def drop(self):
        psql("postgres", f"DROP DATABASE IF EXISTS {self.database} WITH (FORCE)")

    def normal(self, value):
        """Generated values become the order in which this backend first showed them."""
        if isinstance(value, dict):
            return {k: ("<n>" if k in ("latency_ms", "content_length") else self.normal(v)) for k, v in value.items()}
        if isinstance(value, list):
            return [self.normal(v) for v in value]
        if not isinstance(value, str):
            return value
        if value in self.runs:
            return self.runs[value]
        def named(label):
            return lambda m: self.seen.setdefault(m.group(0), f"<{label}{sum(1 for v in self.seen.values() if v.startswith('<' + label))}>")
        return UUID.sub(named("id"), INSTANT.sub("<at>", ELAPSED.sub("<n>", KEY.sub(named("key"), value))))

    def rows(self):
        # An audit reference to a random run id is checked by computing it: it reads as that run.
        for run in psql(self.database, "SELECT run_id FROM incident.runs ORDER BY created_at, run_id").split():
            message = f"sre-audit-v1\0run_id\0{run}".encode()
            self.runs[hmac.new(ENV["AUDIT_HMAC_KEY"].encode(), message, "sha256").hexdigest()] = f"<reference to {self.normal(run)}>"
        tables = psql(self.database, "SELECT table_schema||'.'||table_name FROM information_schema.tables WHERE table_schema IN ('public','incident') AND table_type='BASE TABLE' ORDER BY 1").split()
        dump = {}
        for table in tables:
            lines = psql(self.database, f"SELECT to_jsonb(t) FROM {table} t").splitlines()
            kept = []
            for line in lines:
                row = json.loads(line)
                for secret in ("key_hash", "prefix"):
                    if secret in row:
                        row[secret] = f"<{secret}>"
                # A run command's hash covers the run id, which each backend draws at random, and one
                # with side events covers their instant.
                if table.endswith("transition_commits") and (len(row["result"]["events"]) > 1 or not row["command_id"].startswith(("cmd-", "auto-investigate", "parity-start"))):
                    row["payload_sha256"] = "<covers a random id or an instant>"
                kept.append(row)
            times = ("occurred_at", "created_at", "decided_at", "committed_at", "edited_at", "reviewed_at", "indexed_at", "recorded_at", "first_received_at")
            order = lambda r: (next((r[t] for t in times if r.get(t)), ""), r.get("sequence") or 0, r.get("version") or 0)
            dump[table] = [self.normal(r) for r in sorted(kept, key=order)]
        return dump


def follow(value, saved):
    """Replace `{"$": "name.path"}` and `${name.path}` by a value an earlier answer gave."""
    def look(path):
        name, *rest = path.split(".")
        found = saved[name]
        for part in rest:
            found = found[int(part)] if isinstance(found, list) else found[part]
        return found
    if isinstance(value, dict):
        return look(value["$"]) if set(value) == {"$"} else {k: follow(v, saved) for k, v in value.items()}
    if isinstance(value, list):
        return [follow(v, saved) for v in value]
    if isinstance(value, str):
        return re.sub(r"\$\{([^}]+)\}", lambda m: str(look(m.group(1))), value)
    return value


def difference(a, b, at=""):
    if type(a) is not type(b):
        return [f"{at or '.'}: python {a!r} / blood {b!r}"]
    if isinstance(a, dict):
        return [d for k in sorted(set(a) | set(b)) for d in difference(a.get(k, "<absent>"), b.get(k, "<absent>"), f"{at}.{k}")]
    if isinstance(a, list):
        out = [] if len(a) == len(b) else [f"{at}: {len(a)} items / {len(b)} items"]
        return out + [d for i, (x, y) in enumerate(zip(a, b)) for d in difference(x, y, f"{at}[{i}]")]
    if isinstance(a, str) and a != b and max(len(a), len(b)) > 120:
        start = max(0, next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b))) - 40)
        a, b = a[start:start + 160], b[start:start + 160]
    return [] if a == b else [f"{at or '.'}: python {a!r} / blood {b!r}"]


def run(name):
    spec = importlib.util.spec_from_file_location(name, HERE / "cases" / f"{name}.py")
    case = importlib.util.module_from_spec(spec)
    case.ENV, case.psql = ENV, psql
    spec.loader.exec_module(case)
    settings = getattr(case, "SETTINGS_FOR", lambda kind: getattr(case, "SETTINGS", {}))
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        both = list(pool.map(lambda kind: Backend(kind, name, settings(kind)), ("python", "blood")))
    failures, count = [], 0
    try:
        for backend in both:
            backend.saved = {}
            if hasattr(case, "SETUP_SQL"):
                psql(backend.database, case.SETUP_SQL)
        for step in case.STEPS:
            count += 1
            if "wait" in step:
                time.sleep(step["wait"])
                continue
            answers = []
            try:
                [follow([step.get("path"), step.get("sql"), step.get("body")], b.saved) for b in both]
            except (KeyError, IndexError, TypeError) as missing:
                failures.append((f"{count}. stopped: an earlier answer lacks {missing}", []))
                break
            for backend in both:
                if "sql" in step:
                    psql(backend.database, follow(step["sql"], backend.saved))
                    continue
                headers = dict(step.get("headers", {}))
                if step.get("as"):
                    headers["Authorization"] = "Bearer " + follow(step["as"], backend.saved)
                send = lambda: backend.send(step["method"], follow(step["path"], backend.saved), follow(step.get("body"), backend.saved), follow(headers, backend.saved))
                answer = send()
                # `until` polls a read until its answer meets the condition, for 20 s.
                deadline = time.time() + 20
                while step.get("until") and not step["until"](answer[2]) and time.time() < deadline:
                    time.sleep(0.05)
                    answer = send()
                # The read that met it may have started before the commit it saw: compare the next one.
                if step.get("until"):
                    answer = send()
                if step.get("save"):
                    backend.saved[step["save"]] = answer[2]
                answers.append([answer[0], answer[1], backend.normal(answer[2])])
            if not answers:
                continue
            found = difference(*answers)
            expected = step.get("status")
            if expected and answers[0][0] != expected:
                found.append(f"the case expects {expected}, python answered {answers[0][0]}: {json.dumps(answers[0][2])[:200]}")
            if found:
                failures.append((f"{count}. {step['method']} {step['path']} ({step.get('name', '')})", found))
        time.sleep(getattr(case, "SETTLE", 0))
        for table, found in ((t, difference(p, b)) for (t, p), b in zip(both[0].rows().items(), both[1].rows().values())):
            if found:
                failures.append((f"rows of {table}", found))
    finally:
        for backend in both:
            backend.stop()
            backend.drop()
    lines = [f"{'FAIL' if failures else 'ok  '} {name}: {count} steps, {len(failures)} different"]
    for title, found in failures:
        lines.append(f"  {title}")
        lines += [f"    {d[:300]}" for d in found[:12]]
    return not failures, "\n".join(lines)


if __name__ == "__main__":
    names = sys.argv[1:] or sorted(p.stem for p in (HERE / "cases").glob("*.py"))
    snapshot()
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        passed = True
        for done in concurrent.futures.as_completed([pool.submit(run, name) for name in names]):
            ok, text = done.result()
            passed = passed and ok
            print(text, flush=True)
    sys.exit(0 if passed else 1)
