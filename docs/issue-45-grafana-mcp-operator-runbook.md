# Issue #45 — Grafana MCP operator runbook

This runbook explains how to reproduce the gateway-only Grafana MCP checks and
payment-failure signals on an isolated local stack. See [demo operations](demo-env.md),
[signal definitions](demo-signals.md), and [gateway topology](governed-grafana-mcp-demo.md).
This page is the repeatable procedure, not acceptance by itself. The controlled
HTTP tests are synthetic. The dated, sanitized EC2 execution record is in
[`issue-45-live-2026-10-13.md`](evidence/issue-45-live-2026-10-13.md); do not
substitute its observations for tests of a later candidate.

## Reviewed base and pinned environment

| Item | Pinned value |
|---|---|
| Reviewed base SHA | `6eb5422d83e2c87df85f020027e5cb5c389ce09a` |
| OpenTelemetry Demo | tag `3.0.0`, commit `1755859a9de82c2e5e225be68abc401a5ebf2b4f` |
| Grafana MCP | `grafana/mcp-grafana:1.3.0`, digest `sha256:5114852743e450fe5186b6c1712419843eb4bd295e47e64c452c3aa0fab3c42e` |
| Compose | minimum 2.24.4 (demo `!reset`, gateway harness `!override`) |
| Harness Node image | `node:22.14-alpine@sha256:9bef0ef1e268f60627da9ba7d7605e8831d5b56ad07487d24d1aa386336d1944` |
| Signal sources | Prometheus `webstore-metrics`; OpenSearch `webstore-logs`, index `otel-logs-*` |

The base SHA is not a final tested SHA. Record the full candidate SHA only after
all evidence is collected on that candidate. Other demo image pins are in
[`demo/digests.lock`](../demo/digests.lock) and versions in
[`demo/manifest.yaml`](../demo/manifest.yaml).

## Before starting

- Use a disposable, isolated Docker daemon/context, not merely a different
  checkout or Compose project: the demo fixes the global `grafana-mcp` container
  name and `sre-mcp-boundary` network name. Never reuse or remove another
  project's resources. The demo publishes its declared proxy ports; do not
  assume this is a private network boundary.
- Docker Engine, Compose 2.24.4+, Python with PyYAML, and a local `.env` are
  required. If absent, create `.env` from `.env.example` and fill local-only
  values privately. Do not print, source, attach, or commit `.env`.
- Securely inject `DEMO_HUMAN_API_KEY` and `RESTRICTED_HARNESS_API_KEY` into the
  host shell from a local secret manager. The commands pass only those named
  values to the short-lived harness; they never receive the Grafana MCP token.
- Do not start the upstream agent/full/profiling/test Compose layers. The MCP
  container has anonymous Grafana Admin access; `--disable-write` limits MCP
  writes, but Grafana remains reachable through the published proxy. Therefore
  this procedure cannot claim total isolation or that Grafana is accessible
  only through MCP.
- Do not run a parallel full demo on the shared local Docker daemon when disk
  is below the [15 GB prerequisite](demo-env.md) or fixed demo names collide.
  The dated live run used a dedicated temporary EC2 Docker daemon. The older
  worktree-only boundary observation below is historical partial evidence.

## 1. Start the isolated demo and gateway

Run the repository's bounded demo helper from the repository root. It checks
the pinned checkout and declared host ports; `verify` reports availability and
integrity, **not payment-signal behavior**.

```sh
set -e
python scripts/demo_env.py up
python scripts/demo_env.py verify

export DEMO_STATE_DIR="$PWD/.demo-state"
docker compose --env-file .env -p issue45-gateway \
  -f compose.yaml -f compose.mcp.yaml \
  up -d --build --wait mcp-seed api
docker compose --env-file .env -p issue45-gateway \
  -f compose.yaml -f compose.mcp.yaml build harness
```

The external `sre-mcp-boundary` network and ignored
`.demo-state/grafana-mcp.env` are created by the demo helper. The MCP token is
mounted into `api` only through `compose.mcp.yaml`; never add it to the harness
environment. Set these non-secret inputs once for the remaining commands:

```sh
export DEMO_HUMAN_API_KEY RESTRICTED_HARNESS_API_KEY
test -n "${DEMO_HUMAN_API_KEY:-}" && test -n "${RESTRICTED_HARNESS_API_KEY:-}"
umask 077
EVIDENCE_DIR="$(mktemp -d)"
```

Compose reads the full `.env` for interpolation before selecting services. Use
non-production local values and do not copy that file into evidence. Retain only
reviewed, sanitized evidence, then securely remove the private temporary files
after the acceptance record is complete.

## 2. Run controlled end-to-end checks

These tests start controlled local HTTP servers inside the harness container.
They prove CLI sanitization and branch behavior, **not** real Grafana, audit,
network isolation, or payment signals. Tests are mounted read-only because the
current harness image copies `/source/scripts` but not `tests/`.

```sh
docker compose --env-file .env -p issue45-gateway --profile checks \
  run --rm -v "$PWD/tests:/source/tests:ro" harness \
  node --test \
  /source/tests/test_demo_mcp_gateway_probe.mjs \
  /source/tests/test_demo_mcp_probe.mjs \
  /source/tests/test_demo_signal_cycles.mjs \
  /source/tests/test_gateway_timeout_budget.mjs
```

The gateway probe checks filtered discovery, a metric and log request, then a
denied known-ID request. Its first report must remain `pending`; HTTP 403 alone
does not prove a zero upstream call. The signal test uses the documented
payment-failure queries. The timeout test verifies the client waits 35 seconds,
longer than the gateway's 30-second upstream timeout, without a 30-second test
delay. Keep this controlled result separate from all live evidence.

## 3. Capture public gateway access and reconcile a counter witness

The CLI calls only `/v1/mcp/discovery` and the public
`/v1/mcp/tools/query_*` routes. It uses a generic metric/log smoke query; use
the signal runner in section 6 for payment evidence.

```sh
if docker compose --env-file .env -p issue45-gateway \
  -f compose.yaml -f compose.mcp.yaml run --rm \
  -e DEMO_HUMAN_API_KEY -e RESTRICTED_HARNESS_API_KEY harness \
  node /source/scripts/demo_mcp_gateway_probe.mjs \
  > "$EVIDENCE_DIR/gateway-pending.json"; then
  probe_rc=0
else
  probe_rc=$?
fi
test "$probe_rc" -eq 2
```

The exit status `2` is the expected pending state while the separately sourced
witness is absent. Read only this sanitized report; it includes the denied
request ID, public error code, source/window, and bounded counts, not response
bodies or credentials.

**Required operator input:** obtain a before/after integer witness from a
trusted upstream counter or metadata-only audit source that can isolate this
denied request. The offline reconciler accepts this field/type shape; its
placeholders are explanatory and must be replaced with observations:

```text
{
  "kind": "upstream-counter" or "audit-counter",
  "source": actual trusted source ID,
  "request_id": exact denied.request_id from the pending report,
  "before": actual observed non-negative integer,
  "after": actual observed non-negative integer
}
```

This describes the field/type shape, not paste-ready JSON. Use actual values;
`source` must match `^[A-Za-z0-9_.:-]{1,128}$`, and both counters must be
non-negative safe JSON integers (`after >= before`), not strings. Do not create
a sample witness. The source must correlate to the denied request or its
restricted principal; an aggregate counter affected by the probe's allowed
calls is not sufficient. A 403, a missing row, or an assumed zero is not a
witness. If the source cannot prove the matching before→after zero delta, leave
the probe pending.

After a trusted operator has created and inspected the private witness file,
stage only the sanitized report and witness for the non-root harness. Do not
copy raw audit rows or credentials:

```sh
install -d -m 0755 "$EVIDENCE_DIR/harness-readable"
install -m 0644 "$EVIDENCE_DIR/gateway-pending.json" \
  "$EVIDENCE_DIR/harness-readable/"
install -m 0644 "$EVIDENCE_DIR/witness.json" \
  "$EVIDENCE_DIR/harness-readable/"
docker compose --env-file .env -p issue45-gateway \
  -f compose.yaml -f compose.mcp.yaml run --rm \
  -v "$EVIDENCE_DIR/harness-readable:/source/evidence:ro" harness \
  node /source/scripts/demo_mcp_gateway_probe.mjs \
  --reconcile /source/evidence/gateway-pending.json \
  --witness /source/evidence/witness.json
```

Reconciliation is offline and makes no new gateway calls. Only a matching
request ID and zero delta can pass; a missing, malformed, mismatched, or
non-zero witness fails closed. Retain only the sanitized report, never raw
counter/audit rows.

For a dedicated host with the demo and gateway already running at
`/opt/sre-agent`, the [coordinated E2E artifact](evidence/issue-45-correlated-denial-2026-10-13.sh)
provides the missing same-request witness without giving the harness MCP or
Docker access. Run its contents as root on that **isolated host** (for example,
via the scoped SSM runner used in the [live record](evidence/issue-45-live-2026-10-13.md)):

```sh
bash docs/evidence/issue-45-correlated-denial-2026-10-13.sh
```

It creates a fresh private barrier, runs the exported gateway `runProbe` in
Compose, and pauses only immediately before that probe's restricted POST.
The host checks that MCP netns RX bytes increased during the same probe's
successful metric/log calls, records `before` at the barrier, releases the
denied request, records `after`, and reconciles the **matching request ID**
offline in a second Compose harness. It fails if the positive control is
blind, the denied delta is nonzero, the request/response is wrong, or the
reconciler does not pass. This counter is aggregate RX bytes over the
isolated denied interval, not an HTTP packet count. Keep the private evidence
files on the host; publish only the sanitized result. The recorded invocation
and observed output are in the dated live record and JSON artifact.

## 4. Probe the actual harness network

`demo_mcp_probe.mjs` runs from the gateway overlay's internal `mcp-consumer`
network and tests the service name (`grafana-mcp:8000` by default), every supplied direct IP and every
supplied published endpoint. It emits only target kind, reachability, and
HTTP status. It fails if a target is reachable, a provider-token variable is
present, or a proxy variable is configured. Missing or invalid mandatory IP
inputs produce `unverified`, never `pass`. An absent published port is a
verified metadata state, not an invented endpoint to probe.

Provide actual targets from this isolated demo; do not guess addresses or
ports. This captures the MCP container's addresses without printing them:

```sh
set -e
export MCP_PROBE_HOST=grafana-mcp MCP_PROBE_PORT=8000
export MCP_IPS="$(docker inspect --format \
  '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' grafana-mcp)"
MCP_PORT_BINDINGS="$(docker port grafana-mcp 8000/tcp 2>/dev/null || true)"
if test -z "$MCP_PORT_BINDINGS"; then
  export MCP_PUBLISHED_PORT_STATE=absent MCP_PUBLISHED_ENDPOINTS=
else
  export MCP_PUBLISHED_PORT_STATE=present
  # Supply actual host endpoints routable from the harness, not wildcard binds.
  export MCP_PUBLISHED_ENDPOINTS='<observed-routable-host:port>'
fi
```

The pinned overlay publishes no Grafana MCP port, so the observed empty Docker
mapping plus `MCP_PUBLISHED_PORT_STATE=absent` allows the probe to report that
state explicitly. Without the Docker observation, do not assert absence. If a
custom environment publishes this port, replace the placeholder with every
actual address/port routable from the harness; a literal placeholder remains
invalid and must not be used as evidence. Separately,
`python scripts/demo_env.py verify` checks that only manifest-declared demo
ports are published.

```sh
docker compose --env-file .env -p issue45-gateway \
  -f compose.yaml -f compose.mcp.yaml run --rm \
  -e MCP_PROBE_HOST -e MCP_PROBE_PORT -e MCP_IPS -e MCP_PUBLISHED_ENDPOINTS \
  -e MCP_PUBLISHED_PORT_STATE \
  harness node /source/scripts/demo_mcp_probe.mjs \
  > "$EVIDENCE_DIR/harness-boundary.json"
```

Only `pass` with the required actual IPs and Docker port-state observation
means the supplied name/IP/port set was blocked or absent and the tested harness
had no provider token or proxy variables. Probe the demo proxy separately by
service name, container IP, and host-published port. The pinned proxy remains
reachable to an authorized host and Grafana anonymous Admin is an explicit
risk; do not claim total Grafana isolation.

### Recorded partial live observation (not CA4 acceptance)

The isolated worktree harness was bootstrapped with
`python3 scripts/bootstrap-worktree.py`; the helper reused the existing
worktree project identity. The pinned harness image was built first with an
anonymous Docker config. The following boundary-only run used the running
`grafana-mcp:8000` service name and only its observed IP on
`sre-mcp-boundary`, from the worktree runtime network; the published-endpoint
input was explicitly empty because MCP had no host-port binding. The harness
was not attached to either demo network and received no test credentials:

```sh
python3 scripts/bootstrap-worktree.py
export DOCKER_CONFIG="$(mktemp -d)"
scripts/worktree-compose --profile harness build --pull --quiet harness
export MCP_PROBE_HOST=grafana-mcp MCP_PROBE_PORT=8000
export MCP_IPS="$(docker inspect --format \
  '{{range $name, $network := .NetworkSettings.Networks}}{{if eq $name "sre-mcp-boundary"}}{{$network.IPAddress}}{{end}}{{end}}' grafana-mcp)"
export MCP_PUBLISHED_ENDPOINTS=
scripts/worktree-compose --profile harness run --pull never --rm --no-deps \
  -e MCP_PROBE_HOST -e MCP_PROBE_PORT -e MCP_IPS -e MCP_PUBLISHED_ENDPOINTS \
  harness node /source/scripts/demo_mcp_probe.mjs
```

Two runs exited `2` with `status=unverified`: service-name and direct-IP
targets were blocked; the provider token was absent and proxy variables were
absent; `mandatory_targets_missing` remained because the MCP container has no
published host port. The result is a real reachability observation for the
supplied targets, **not** proof of complete isolation or a CA4 pass. The live
`otel-demo`/`grafana-mcp` container remained unchanged (observed ID prefix
`795d6e8`), and the worktree runtime network was removed afterward. No other
stack was changed.

## 5. Marker and failure-path evidence

The controlled gateway E2E injects synthetic private markers into fake HTTP
responses and asserts they do not appear in CLI summaries. It also checks
normalized `upstream_timeout`/`upstream_unavailable` error kinds. The separate
timeout-budget test verifies the 35-second client timeout. These are simulated
transport checks, not observations from live gateway logs or the audit store.

There is no versioned live marker injector or log/audit export command in the
current scripts. The dated EC2 run used a one-off injector and scanned public
responses, four container logs, metadata-only audit, incident tables, and saved
evidence without printing the marker. For a repeat run, supply a
unique non-secret marker and a private directory containing the relevant log,
metadata-only audit, and evidence exports. Search quietly so matches never
print raw content:

```sh
set -e
test -n "${MCP_MARKER:-}" && test -d "${MARKER_SCAN_DIR:?operator must supply private export directory}"
if grep -RqlF -- "$MCP_MARKER" "$MARKER_SCAN_DIR" "$EVIDENCE_DIR"; then
  scan_rc=0
else
  scan_rc=$?
fi
if test "$scan_rc" -eq 0; then
  printf '%s\n' 'FAIL: marker found in a scanned surface'
elif test "$scan_rc" -eq 1; then
  printf '%s\n' 'PASS: no marker found in the supplied scanned surfaces'
else
  printf '%s\n' 'UNVERIFIED: one or more surfaces could not be scanned'
  exit 2
fi
```

Run this only after the real marker was safely injected and all requested
surfaces were exported. An empty/incomplete directory is not proof of absence;
without the injector and exports, marker-search acceptance remains pending.
Never attach raw logs, audit rows, query bodies, `.env`, or private temporary
files.

## 6. Capture two payment-failure cycles

`demo_env.py verify` is availability/integrity only. The signal runner uses the
published PromQL for checkout/service errors and the documented checkout and
proxy log queries. Metrics use `increase(...[2m])`; logs use `now-2m..now`.
Wait at least 150 seconds after each `up`, `fail`, or `reset` state change before
capture. Each report contains source, window, capture time, and safe counts;
no trace IDs or raw logs are emitted.

Use this shell helper after creating the private evidence directory above:

```sh
set -e
capture_phase() {
  cycle="$1"; phase="$2"; since="$3"
  docker compose --env-file .env -p issue45-gateway \
    -f compose.yaml -f compose.mcp.yaml run --rm \
    -e DEMO_HUMAN_API_KEY -e MCP_GATEWAY_URL \
    harness node /source/scripts/demo_signal_cycles.mjs capture \
    --cycle "$cycle" --phase "$phase" --settled-since "$since" \
    > "$EVIDENCE_DIR/cycle-${cycle}-${phase}.json"
}
export MCP_GATEWAY_URL=http://api:8000

python scripts/demo_env.py up
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; sleep 150
capture_phase 1 baseline "$since"
python scripts/demo_env.py fail
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; sleep 150
capture_phase 1 failure "$since"
python scripts/demo_env.py reset
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; sleep 150
capture_phase 1 reset "$since"
capture_phase 2 baseline "$since"
python scripts/demo_env.py fail
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; sleep 150
capture_phase 2 failure "$since"
python scripts/demo_env.py reset
since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; sleep 150
capture_phase 2 reset "$since"
```

Review the six generated JSON summaries for sensitive values. The private
`mktemp -d` directory is mode `0700`, so the non-root harness cannot read it
when mounted directly. Stage **only the reviewed summaries** in a readable
subdirectory and mount that subdirectory read-only:

```sh
install -d -m 0755 "$EVIDENCE_DIR/harness-readable"
for cycle in 1 2; do
  for phase in baseline failure reset; do
    install -m 0644 "$EVIDENCE_DIR/cycle-$cycle-$phase.json" \
      "$EVIDENCE_DIR/harness-readable/"
  done
done

docker compose --env-file .env -p issue45-gateway \
  -f compose.yaml -f compose.mcp.yaml run --rm \
  -v "$EVIDENCE_DIR/harness-readable:/source/evidence:ro" harness \
  node /source/scripts/demo_signal_cycles.mjs verify \
  /source/evidence/cycle-1-baseline.json \
  /source/evidence/cycle-1-failure.json \
  /source/evidence/cycle-1-reset.json \
  /source/evidence/cycle-2-baseline.json \
  /source/evidence/cycle-2-failure.json \
  /source/evidence/cycle-2-reset.json
```

The verifier reads six saved reports offline and passes only if both cycles
contain baseline, failure, and reset observations. Failure requires checkout
error spans, several stalled orders, no successful payment/order-completion
logs, and proxy 500s. Baseline/reset require zero checkout errors, completed
orders, at most one edge-of-window stalled order, proxy 200s, and no proxy 500s.
It intentionally does not treat health or a lone stalled order as the signal.
Do not replace failed or missing real captures with the controlled test output.

Stop only the scoped gateway project and demo when finished; do not remove
volumes or clean up Docker globally:

```sh
docker compose --env-file .env -p issue45-gateway \
  -f compose.yaml -f compose.mcp.yaml down
python scripts/demo_env.py down
```

## CA1–CA8 evidence crosswalk

These rows use the current Project #8 item #45 criteria and the
[dated live execution record](evidence/issue-45-live-2026-10-13.md). Controlled
tests are separate from real Grafana/harness observations.

| CA | Criterion | Live observation | Remaining limit |
|---|---|---|---|
| CA1 | Real Prometheus metric and OpenSearch log through gateway | Both returned HTTP 200 through real harness/gateway, one result each with source/window | Retest at committed candidate SHA |
| CA2 | Restricted known-ID denial before MCP with zero-upstream witness | The coordinated all-in-one harness probe returned metric/log 200, restricted 403, in-run RX positive control +5722 bytes, then 101124→101124 RX for its own denial ID; matching audit and offline reconciliation passed | Aggregate RX counter isolates the denied interval, not packet-level attribution; retest at committed candidate SHA |
| CA3 | Filtered discovery | Public discovery exposed only the two authorized query tools | Retest at committed candidate SHA |
| CA4 | No name/IP/published-port bypass, no provider token, inspect proxy routes | Real host-proxy bypass found, then blocked from harness by internal `mcp-consumer`; MCP name/IP and proxy name/IP/host routes blocked; MCP port absent | Supplied routes only; inspect future host changes anew |
| CA5 | Read-only MCP with Admin/bypass risk explicit | `--disable-write`, 10 tools with no write-like names; anonymous Grafana Admin and host proxy remain | Never claim total Grafana isolation |
| CA6 | Marker absent from logs, audit, public snapshots, evidence | 422/502 normalized responses; no marker in four logs, audit or saved evidence. Follow-up: a real PostgreSQL snapshot containing a private synthetic marker returned public HTTP 200 with populated incident/run but no marker; detail/timeline were also clean | Controlled bridge into incident state, not a real MCP-result-to-incident journey; private state intentionally retains the marker |
| CA7 | Normalized timeout/failure without raw leakage or retry/fallback | Real 503 stopped MCP and 504 paused MCP; a direct API→MCP packet counter with a positive control observed three POSTs on a cold successful metric session and exactly one on a warm real-MCP timeout (504 after 30.81 s), with no token/body leakage | Counts HTTP request-line starts, deduplicated by TCP sequence; the three JSON-RPC method names are inferred from source, not packet-body inspection |
| CA8 | Two fail → signal → reset cycles with baseline | Six real reports passed the offline verifier with failure and recovery counts | Retest at committed candidate SHA |

The older worktree-network probe above remains partial historical evidence;
the dated EC2 run is the current live observation. See its CA6/CA7 follow-up
for the populated-snapshot fixture, independent attempt counts, the later
unmodified direct-link packet count, and precise limits. The AWS demo helper's
`connect` allows only declared host ports; do not publish internal MCP: use
scoped SSM execution within its isolated instance for the direct-link check.
The [sanitized direct-link report](evidence/issue-45-direct-mcp-2026-10-13.json)
records the positive control, cold/warm POST counts and recovery state.

## Evidence record

Before reporting acceptance, record the full candidate SHA, base SHA,
environment/Compose versions, actual commands and exit statuses, and only
sanitized summaries. The current reviewed base is `6eb5422d83e2c87df85f020027e5cb5c389ce09a`;
the live execution record has file hashes but no committed tested candidate
SHA. See [`docs/pr-evidence.md`](pr-evidence.md) for PR-specific evidence
fields and containerized reproduction rules.
