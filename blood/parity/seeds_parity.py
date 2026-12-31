#!/usr/bin/env python3
"""Differential check of the Blood seed against the Python one.

Each scenario starts from twin copies of a freshly migrated, empty database and runs the same
commands with both programs. The exit code, the standard output, the reason of a refusal and every
table row must be equal. A key hash is random, so instead each program must authenticate, and so
converge on, a database the other one seeded.

    python3 blood/parity/seeds_parity.py      # exit 1 on a difference
"""
import concurrent.futures, functools, json, os, queue, re, subprocess, sys

from parity import DB, ENV, HERE, Backend, difference, dsn, psql

BINARY = os.environ.get("BLOOD_SEEDS", str(HERE.parent / "sre-seeds"))
IMAGE, TEMPLATE = f"{ENV['COMPOSE_PROJECT_NAME']}-api", "parity_migrated_edge"
VALID = {"ADMIN_HUMAN_API_KEY": "sre_admn_0123456789abcdefghijklmnop", "DEMO_HUMAN_API_KEY": "sre_demo_0123456789abcdefghijklmnop",
         "INCIDENT_HARNESS_API_KEY": "sre_inci_0123456789abcdefghijklmnop", "RESTRICTED_HARNESS_API_KEY": "sre_rest_0123456789abcdefghijklmnop",
         "TRIAGE_AGENT_MODEL": "openai/gpt-4o-mini", "TRIAGE_AGENT_PROVIDER": "openai", "REMEDIATION_AGENT_MODEL": "anthropic/claude-3.5-haiku", "REMEDIATION_AGENT_PROVIDER": "anthropic"}
OTHER = {"TRIAGE_AGENT_MODEL": "google/gemini-flash:free", "TRIAGE_AGENT_PROVIDER": "google"}
UNSET = [*VALID, "DATABASE_URL", "TELEGRAM_BOT_TOKEN", "TELEGRAM_DIGEST_HOUR", "TELEGRAM_TIMEZONE", "TELEGRAM_DIGEST_TIMEZONE"]
DIGEST = re.compile(r"digest=([0-9a-f]{64})")


# The Python program's own entry point, run again and again in one process: starting an interpreter
# for each of the hundred runs would take longer than everything else here.
SERVE = """
import asyncio, contextlib, io, json, os, sys, traceback
entry = compile(sys.argv[1], "entry", "eval")
for line in sys.stdin:
    job = json.loads(line)
    for name in job["unset"]: os.environ.pop(name, None)
    os.environ.update(job["env"])
    sys.argv, out, err, code = ["program", *job["args"]], io.StringIO(), io.StringIO(), 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try: eval(entry)
        except SystemExit as stop: code = stop.code if isinstance(stop.code, int) else 1
        except BaseException: traceback.print_exc(); code = 1
    print(json.dumps([code, out.getvalue(), err.getvalue()]), flush=True)
"""


class Worker:
    """One such process; `entry` is the Python expression that runs the program once."""
    idle = queue.Queue()

    def __init__(self, entry="asyncio.run(__import__('sre_agent.persistence.seeds', fromlist=['_run'])._run())"):
        self.process = subprocess.Popen(["docker", "run", "--rm", "-i", "--network", "host", IMAGE, "python", "-c", SERVE, entry], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        Worker.idle.put(self)

    @classmethod
    def lend(cls, args, env):
        worker = cls.idle.get()
        try:
            return worker.ask(args, env)
        finally:
            cls.idle.put(worker)

    def close(self):
        self.process.stdin.close()
        self.process.wait(10)

    def ask(self, args, env):
        job = {"args": args, "env": env, "unset": UNSET}
        self.process.stdin.write(json.dumps(job) + "\n")
        self.process.stdin.flush()
        code, out, err = json.loads(self.process.stdout.readline())
        return subprocess.CompletedProcess(args, code, out, err)


def run(kind, database, args, change):
    env = {k: v for k, v in (VALID | change).items() if v is not None}
    if "DATABASE_URL" not in env:
        env["DATABASE_URL"] = dsn(database) if kind == "python" else dsn(database, "postgres", "?sslmode=disable")
    if kind == "python":
        done = Worker.lend(args, env)
    else:
        done = subprocess.run([BINARY, *args], env=env, capture_output=True, text=True, timeout=60)
    reason = (done.stderr.strip().splitlines() or [""])[-1]
    return {"exit": done.returncode, "out": done.stdout, "reason": reason.split("Error: ")[-1].split("SeedConflict: ")[-1] if done.returncode == 1 else ""}


class Twin(Backend):
    """Only the row reading of a backend, over a database this script made."""
    def __init__(self, database):
        self.database, self.seen = database, {}

    def rows(self):
        """Every table's rows in one query, ordered and named as the shared harness does."""
        dump = {table: [] for table in tables()}
        for line in psql(self.database, " UNION ALL ".join(f"SELECT jsonb_build_array('{t}', to_jsonb(t)) FROM {t} t" for t in tables())).splitlines():
            table, row = json.loads(line)
            for secret in ("key_hash",):
                if secret in row:
                    row[secret] = f"<{secret}>"
            dump[table].append(row)
        order = lambda row: json.dumps([row.get("occurred_at") or row.get("created_at") or "", {k: v for k, v in row.items() if k not in ("event_id", "correlation")}], sort_keys=True)
        return {table: [self.normal(row) for row in sorted(rows, key=order)] for table, rows in dump.items()}


ROUTING = "UPDATE resources SET concrete_model = 'x/y', status = 'inactive' WHERE resource_id = 'triage-agent'"
REVOKE = "UPDATE grants SET status = 'revoked' WHERE grant_id = 'grant-admin-human-admin-read-audit'"
SEED, CHECK, MCP = ([], {}), (["--check-routing"], {}), (["--seed-mcp"], {})
AGAIN = [(sql, SEED) for sql in (
    "UPDATE principals SET kind = 'agent' WHERE principal_id = 'demo-human'", "UPDATE principals SET display_name = 'x' WHERE principal_id = 'demo-human'",
    "UPDATE principals SET status = 'inactive' WHERE principal_id = 'demo-human'", "UPDATE principals SET updated_at = now() WHERE principal_id = 'demo-human'",
    "UPDATE credentials SET prefix = 'sre_zzzz' WHERE credential_id = 'credential-demo-human'", "UPDATE credentials SET expires_at = now() WHERE credential_id = 'credential-demo-human'",
    "UPDATE credentials SET status = 'revoked', revoked_at = now() WHERE credential_id = 'credential-demo-human'",
    "UPDATE credentials SET key_hash = (SELECT key_hash FROM credentials WHERE credential_id = 'credential-admin-human') WHERE credential_id = 'credential-demo-human'",
    "DELETE FROM credentials WHERE credential_id = 'credential-demo-human'", "UPDATE resources SET visibility = 'public' WHERE resource_id = 'triage-agent'", ROUTING,
    "UPDATE grants SET created_at = now() WHERE grant_id = 'grant-incident-harness-invoke-triage-agent'", "UPDATE grants SET action = 'admin.other' WHERE grant_id = 'grant-admin-human-admin-read-audit'",
    "UPDATE resources SET status = 'inactive' WHERE resource_id = 'audit'")]
# name -> steps: SQL text, (arguments, environment changes), or "reconcile" with the digest of the last check.
SCENARIOS = {
    "a fresh seed, twice, then the demo's MCP": [SEED, SEED, MCP, MCP, CHECK],
    "drift, check and reconcile": [SEED, ([], OTHER), (["--check-routing"], OTHER), ("reconcile", OTHER), (["--check-routing"], OTHER), ([], OTHER), (["--reconcile-routing", "0" * 64], {}), CHECK],
    "a routing row is missing": [SEED, "DELETE FROM grants WHERE action = 'invoke'; DELETE FROM resources WHERE resource_id = 'triage-agent'", CHECK, ("reconcile", {}), CHECK],
    "check and reconcile before any seed": [CHECK, ("reconcile", {}), CHECK],
    "revoked grants come back": [SEED, REVOKE, SEED, SEED, "UPDATE grants SET status = 'revoked' WHERE action IN ('admin.read', 'invoke')", SEED, SEED],
    "administrative rows are missing": [SEED, "DELETE FROM grants WHERE resource_id IN ('audit', 'usage'); DELETE FROM resources WHERE resource_id IN ('audit', 'usage')", SEED, SEED],
    "a grant id is gone but its authority is active": [SEED, "UPDATE grants SET grant_id = 'grant-other' WHERE grant_id = 'grant-admin-human-admin-read-audit'", SEED],
    "someone else's rows": ["INSERT INTO resources (resource_type, resource_id, status) VALUES ('administrative_control', 'audit', 'active')", SEED],
    "MCP needs its principals": [MCP],
    "MCP converges": [SEED, MCP, "UPDATE grants SET status = 'revoked' WHERE action LIKE 'mcp.%'; UPDATE resources SET status = 'inactive', description = 'x', tags = NULL WHERE resource_type = 'mcp_tool'; DELETE FROM grants WHERE resource_type = 'mcp_server'; DELETE FROM resources WHERE resource_type = 'mcp_server'", MCP, MCP],
    "MCP server differs": [SEED, MCP, "UPDATE mcp_servers SET endpoint = 'http://other'", MCP],
    "MCP tool differs": [SEED, MCP, "UPDATE mcp_tools SET tags = '[\"x\"]' WHERE tool_id = 'query_elasticsearch'", MCP],
    "MCP grant differs": [SEED, MCP, "UPDATE grants SET action = 'mcp.other' WHERE grant_id = 'grant-demo-human-mcp-discovery'", MCP],
    "refused settings": [([], {name: value}) for name, value in (
        ("DATABASE_URL", ""), ("ADMIN_HUMAN_API_KEY", None), ("RESTRICTED_HARNESS_API_KEY", ""), ("DEMO_HUMAN_API_KEY", "change-me"), ("DEMO_HUMAN_API_KEY", "sre_" + "a" * 129), ("DEMO_HUMAN_API_KEY", "sre_admn" + "b" * 30),
        ("TRIAGE_AGENT_MODEL", None), ("REMEDIATION_AGENT_PROVIDER", ""), ("TRIAGE_AGENT_MODEL", "<lab/model>"), ("TRIAGE_AGENT_PROVIDER", "<p>"), ("TRIAGE_AGENT_MODEL", "missing-slash"), ("TRIAGE_AGENT_PROVIDER", "p" * 101))]
        + [(["--check-routing"], {"TRIAGE_AGENT_MODEL": None}), (["--nope"], {}), (["--reconcile-routing"], {}), (["--check-routing", "--seed-mcp"], {})],
}
for number, (sql, step) in enumerate(AGAIN):
    SCENARIOS[f"changed by hand {number + 1}"] = [("undo", sql), step]


def template():
    if TEMPLATE not in psql("postgres", "SELECT datname FROM pg_database").split():
        psql("postgres", f"CREATE DATABASE {TEMPLATE}")
        subprocess.run(["docker", "run", "--rm", "--network", "host", "-e", f"DATABASE_URL={dsn(TEMPLATE)}", IMAGE, "alembic", "upgrade", "head"], check=True, capture_output=True)


@functools.cache
def tables():
    return psql(TEMPLATE, "SELECT table_schema||'.'||table_name FROM information_schema.tables WHERE table_schema IN ('public','incident') AND table_type='BASE TABLE' ORDER BY 1").split()


def scenario(item):
    number, (name, steps) = item
    twins = {kind: Twin(f"parity_seeds_{kind}_{number}_{os.getpid()}") for kind in ("python", "blood")}
    failures, digest = [], {}
    try:
        for twin in twins.values():
            psql("postgres", f"CREATE DATABASE {twin.database} TEMPLATE {TEMPLATE}")
        for count, step in enumerate(steps, 1):
            if isinstance(step, str):
                for twin in twins.values():
                    psql(twin.database, step)
                continue
            if step[0] == "undo":  # a seeded database, changed by hand
                for kind, twin in twins.items():
                    run(kind, twin.database, [], {})
                    psql(twin.database, step[1])
                continue
            results = {}
            for kind, twin in twins.items():
                args = ["--reconcile-routing", digest[kind]] if step[0] == "reconcile" else step[0]
                results[kind] = run(kind, twin.database, args, step[1])
                if found := DIGEST.search(results[kind]["out"]):
                    digest[kind] = found.group(1)
            rows = {kind: twin.rows() for kind, twin in twins.items()}
            found = difference(results["python"], results["blood"]) + difference(rows["python"], rows["blood"])
            if found:
                failures.append((f"{count}. {step}", found))
        if name.startswith("a fresh seed"):
            for reader, writer in (("python", "blood"), ("blood", "python")):
                if run(reader, twins[writer].database, [], {}) != {"exit": 0, "out": "seed converged\n", "reason": ""}:
                    failures.append((f"{reader} verifies the keys {writer} hashed", ["it did not converge"]))
    finally:
        for twin in twins.values():
            twin.drop()
    lines = [f"{'FAIL' if failures else 'ok  '} seeds {name}: {len(steps)} steps, {len(failures)} different"]
    for title, found in failures:
        lines += [f"  {title}"] + [f"    {line[:300]}" for line in found[:10]]
    return not failures, "\n".join(lines)


if __name__ == "__main__":
    template()
    wanted = [item for item in enumerate(SCENARIOS.items()) if not sys.argv[1:] or any(a in item[1][0] for a in sys.argv[1:])]
    workers = [Worker() for _ in range(3)]
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        results = list(pool.map(scenario, wanted))
    for worker in workers:
        worker.close()
    print("\n".join(text for _, text in results))
    sys.exit(0 if all(good for good, _ in results) else 1)
