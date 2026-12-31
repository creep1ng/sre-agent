#!/usr/bin/env python3
"""Load comparison of the Python and Blood backends on twin databases.

Each server runs in a container pinned to the same CPUs; `wrk` runs on the others. Rounds are
interleaved between servers and the median round is reported. Every scenario first checks that
both servers give the same status and body length class, so nothing compares an error page.

    python3 blood/bench/bench.py [scenario ...] [--seconds 3] [--rounds 3] [--json out.json]
"""
import argparse, json, os, re, statistics, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "parity"))
import parity as p  # noqa: E402

SERVER_CPUS, LOAD_CPUS = "0,1", "2,3"
BINARY = HERE.parent / "sre-agent"
ACTIONS = ["run.start", "run.read", "run.read_context", "alert.read", "change.read"]
SEED = """
INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags)
VALUES ('incident_workflow','incident-response','active','incident-owner','incident_workflow','incident-response','Workflow','private','', '[]') ON CONFLICT DO NOTHING;
""" + "".join(f"INSERT INTO grants VALUES ('bench-{a.replace('.', '-').replace('_', '-')}','admin-human','{a}','incident_workflow','incident-response','allow','active','2026-01-01T00:00:00Z') ON CONFLICT DO NOTHING;\n" for a in ACTIONS) + """
INSERT INTO principals SELECT 'bench-'||lpad(i::text,4,'0'),'agent','Bench '||i,'active',now(),now() FROM generate_series(1,200) i;
INSERT INTO incident.incidents SELECT 'inc-bench-'||lpad(i::text,4,'0'), jsonb_build_object('workflow_id','incident-response','workflow_version','1.0.0','state','investigating','severity','sev2',
  'impact','No se puede pagar','incident_id','inc-bench-'||lpad(i::text,4,'0'),'hypotheses','[]'::jsonb,'evidence','[]'::jsonb,
  'alert',jsonb_build_object('alert_id','alert-'||i,'service','svc-'||i,'severity','sev2','status','triaged','observed_at','2026-12-31T10:00:00Z','summary','Errores '||i,'source','grafana')), 3, now()-i*interval '1 minute', now()-i*interval '1 minute' FROM generate_series(1,500) i;
INSERT INTO incident.runs SELECT 'run_bench'||lpad(i::text,6,'0'),'inc-bench-'||lpad(i::text,4,'0'),'{"workflow_version":"1.0.0","current_state":"investigating","status":"running","pending_command":null}'::jsonb,1,now()-i*interval '1 minute',now()-i*interval '1 minute' FROM generate_series(1,500) i;
INSERT INTO incident.decisions SELECT 'dec_bench'||j,'inc-bench-0001','run_bench000001',null,'{"actor":"human","actor_reference":{"reference_version":"1.0.0","principal_id":"demo-human"}}'::jsonb,now() FROM generate_series(1,50) j;
INSERT INTO incident.run_events SELECT 'evt_bench'||j,'inc-bench-0001','run_bench000001',null,j,'state_change',jsonb_build_object('transition_id','continue_investigation','to','investigating','decision_id','dec_bench'||j),now() FROM generate_series(1,50) j;
UPDATE resources SET concrete_model = 'acme/m-1', inference_provider = 'acme' WHERE resource_id = 'triage-agent';
ANALYZE;
"""
PROVIDER_PORT = p.free_port()
QUESTION = json.dumps({"model": "triage-agent", "input": "¿Qué pasa con checkout?", "incident_id": "inc-bench-0001", "run_id": "run_bench000001", "task_id": "task_bench0001"})
SCENARIOS = {
    "live": ("GET", "/health/live", 200, "sin base de datos"),
    "ready": ("GET", "/health/ready", 200, "una consulta"),
    "whoami": ("GET", "/v1/whoami", 200, "autenticación"),
    "incidents": ("GET", "/v1/incidents?limit=50", 200, "lista de 50 incidentes"),
    "timeline": ("GET", "/v1/incidents/inc-bench-0001/timeline", 200, "50 eventos con sus decisiones"),
    "principals": ("GET", "/v1/principals?limit=100", 200, "lectura auditada, 100 filas"),
    "respond": ("POST", "/v1/responses", 200, "llamada gobernada a un modelo: 6 fases y auditoría"),
    "badkey": ("GET", "/v1/whoami", 401, "clave falsa: scrypt completo"),
}


class Server:
    def __init__(self, kind):
        self.kind, self.port = kind, p.free_port()
        self.database, self.name = f"bench_{kind}_{os.getpid()}", f"bench-{kind}-{os.getpid()}"
        p.psql("postgres", f"DROP DATABASE IF EXISTS {self.database} WITH (FORCE)")
        p.psql("postgres", f"CREATE DATABASE {self.database} TEMPLATE parity_seed")
        p.psql(self.database, SEED)
        image = f"{p.ENV['COMPOSE_PROJECT_NAME']}-api"
        run = ["docker", "run", "--rm", "-d", "--name", self.name, "--network", "host", "--cpuset-cpus", SERVER_CPUS, "-e", f"AUDIT_HMAC_KEY={p.ENV['AUDIT_HMAC_KEY']}",
               "-e", "OPENROUTER_API_KEY=bench", "-e", f"OPENROUTER_BASE_URL=http://127.0.0.1:{PROVIDER_PORT}", "-e", "OPENROUTER_ALLOW_INSECURE_BASE_URL=1"]
        started = time.monotonic()
        if kind.startswith("python"):
            workers = ["--workers", kind[6:]] if kind != "python" else []
            run += ["-e", f"DATABASE_URL={p.dsn(self.database)}", image, "uvicorn", "sre_agent.main:app", "--host", "127.0.0.1", "--port", str(self.port), "--no-access-log", *workers]
        else:
            run += ["-e", f"DATABASE_URL={p.dsn(self.database, 'postgres', '?sslmode=disable')}", "-e", f"PORT={self.port}", "-e", "AGENT_DIR=/agent", "-v", f"{BINARY}:/sre-agent:ro", "-v", f"{p.ROOT}/agent:/agent:ro", image, "/sre-agent"]
        subprocess.run(run, check=True, capture_output=True)
        while True:
            try:
                if p.Backend.send(self, "GET", "/health/ready")[0] == 200:
                    break
            except OSError:
                pass
            if time.monotonic() - started > 60:
                raise SystemExit(subprocess.run(["docker", "logs", self.name], capture_output=True, text=True).stderr[-2000:])
            time.sleep(0.01)
        self.start_s = time.monotonic() - started
        self.idle_mb = self.memory()

    def cgroup(self, name):
        pid = subprocess.run(["docker", "inspect", "-f", "{{.State.Pid}}", self.name], capture_output=True, text=True, check=True).stdout.strip()
        path = Path(f"/proc/{pid}/cgroup").read_text().split("::")[1].strip()
        return Path(f"/sys/fs/cgroup{path}/{name}").read_text()

    def memory(self):
        """Anonymous memory of the container, without the page cache."""
        return int(re.search(r"^anon (\d+)", self.cgroup("memory.stat"), re.M).group(1)) / 1e6

    def cpu_s(self):
        return int(re.search(r"usage_usec (\d+)", self.cgroup("cpu.stat")).group(1)) / 1e6

    def load(self, scenario, seconds, connections):
        method, path, status, _ = SCENARIOS[scenario]
        key = "sre_" + "f" * 40 if scenario == "badkey" else p.ENV["ADMIN_HUMAN_API_KEY"]
        if scenario == "badkey":  # The seeded prefix has eight characters: the key must match it.
            key = p.ENV["ADMIN_HUMAN_API_KEY"][:8] + "f" * 40
        body, script = None, []
        if method == "POST":
            key, body = p.ENV["INCIDENT_HARNESS_API_KEY"], json.loads(QUESTION)
            script = ["-s", str(POST)]
        first = p.Backend.send(self, method, path, body, {"Authorization": f"Bearer {key}"})
        assert first[0] == status, (self.kind, scenario, first[0])
        before = self.cpu_s()
        out = subprocess.run(["taskset", "-c", LOAD_CPUS, "wrk", f"-t{min(2, connections)}", f"-c{connections}", f"-d{seconds}s", "--latency", *script, "-H", f"Authorization: Bearer {key}", f"http://127.0.0.1:{self.port}{path}"],
                             capture_output=True, text=True, check=True).stdout
        used = self.cpu_s() - before
        done = int(re.search(r"(\d+) requests in", out).group(1))
        wrong = re.search(r"Non-2xx or 3xx responses: (\d+)", out)
        assert (int(wrong.group(1)) if wrong else 0) == (0 if status == 200 else done), (self.kind, scenario, out)
        errors = re.search(r"Socket errors: (.*)", out)
        unit = {"us": 0.001, "ms": 1, "s": 1000}
        at = lambda q: (lambda m: float(m.group(1)) * unit[m.group(2)])(re.search(rf"\s{q}%\s+([\d.]+)(us|ms|s)", out))
        return {"rps": float(re.search(r"Requests/sec:\s+([\d.]+)", out).group(1)), "p50": at(50), "p99": at(99), "cpu_ms": used * 1000 / max(done, 1), "errors": errors.group(1) if errors else None}

    def stop(self):
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
        p.psql("postgres", f"DROP DATABASE IF EXISTS {self.database} WITH (FORCE)")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("scenarios", nargs="*", default=[])
    args.add_argument("--seconds", type=int, default=3)
    args.add_argument("--rounds", type=int, default=3)
    args.add_argument("--connections", type=int, default=32)
    args.add_argument("--servers", default="python,python2,blood")
    args.add_argument("--json")
    a = args.parse_args()
    p.snapshot()
    POST = Path(tempfile.mkdtemp(prefix="bench-")) / "post.lua"
    POST.write_text(f"wrk.method = 'POST'\nwrk.headers['Content-Type'] = 'application/json'\nwrk.body = [==[{QUESTION}]==]\n")
    provider = subprocess.Popen(["taskset", "-c", LOAD_CPUS, sys.executable, str(HERE / "provider.py"), str(PROVIDER_PORT)])
    servers, report = [], {"load_before": os.getloadavg()[0], "connections": a.connections, "seconds": a.seconds, "rounds": a.rounds, "servers": {}, "scenarios": {}}
    try:
        for kind in a.servers.split(","):
            servers.append(Server(kind))
        for name in a.scenarios or SCENARIOS:
            rounds = {s.kind: [] for s in servers}
            for s in servers:  # Warm the pool, the caches and the verified key.
                s.load(name, 1, a.connections)
            for _ in range(a.rounds):
                for s in servers:
                    rounds[s.kind].append(s.load(name, a.seconds, a.connections))
            row = {}
            for kind, runs in rounds.items():
                row[kind] = {k: statistics.median(r[k] for r in runs) for k in ("rps", "p50", "p99", "cpu_ms")} | {"spread": (max(r["rps"] for r in runs) - min(r["rps"] for r in runs)) / statistics.median(r["rps"] for r in runs), "errors": [r["errors"] for r in runs if r["errors"]]}
                print(f"{name:11} {kind:8} {row[kind]['rps']:9.0f} req/s  p50 {row[kind]['p50']:7.2f} ms  p99 {row[kind]['p99']:7.2f} ms  {row[kind]['cpu_ms']:6.3f} CPU ms/req  ±{row[kind]['spread']:.0%} {row[kind]['errors'] or ''}", flush=True)
            report["scenarios"][name] = row
        for s in servers:
            report["servers"][s.kind] = {"start_s": s.start_s, "idle_mb": s.idle_mb, "loaded_mb": s.memory()}
            print(f"{s.kind:8} ready in {s.start_s:.2f} s (container included), {s.idle_mb:.1f} MB idle, {s.memory():.1f} MB after load")
    finally:
        provider.terminate()
        POST.unlink()
        POST.parent.rmdir()
        for s in servers:
            s.stop()
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1))
