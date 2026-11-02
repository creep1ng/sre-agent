# flag.set on the OTel demo on EC2, 2026-11-02 (#724)

The registered action catalog working on the EC2 instance: the agent proposes a catalog
operation, a person approves it, the deploy-executor turns the fault off with no operator
shell, and the signal recovers. Design and limits:
[the deploy-executor](../../deploy-executor.md#flagset-on-the-otel-demo-724).

Branch `t3/724-ec2-catalog-*` on top of `t3/724-base`: the 2026-11-01 integration branch (#924)
merged locally with Camilo's #722 stack (#919–#923), with `20261030_05` re-chained onto
`20261031_01` as the merge train does.

## Local, with the stand-in (`local/`)

`compose.yaml` + `compose.local-flow.yaml` + `compose.local-flow-flags.yaml`: the real API,
console and deploy-executor with the EC2 catalog; the instance's own `mcp_guest.py serve-flags`
as the stand-in listener; a scripted model. The rule `checkout-payment-error-rate` fires while
the stand-in's `paymentUnreachable` is not `off`.

- `checks.json`: the api cannot resolve `otel-flags`; an unsigned `flag.set` gets 401;
  `paymentUnreachable=on` and `loadGeneratorTraffic=off` get 422 `flag_not_allowed`; no flag
  moved. With the listener's token, the listener itself answered 401 to a wrong token and 403
  to `paymentUnreachable=on`, `loadGeneratorTraffic=off` and `paymentFailure=50%`.
- `flow.json`: fault → incident → proposal `flag.set {flag: paymentUnreachable, variant: off}`
  on `checkout` → API approval → receipt `exe_07d6bb70ca42f783` (`flag_set`, `on → off`,
  41 ms) → incident `verifying` → alert resolved 2 s later → timeline «Mitigation approved; the
  deploy-executor ran flag.set on checkout: flag_set (paymentUnreachable → off).»
- `incident.png`: the RC-2 incident page afterwards, captured by `capture.spec.ts` in
  `incident-console-e2e` (`INCIDENT_ID=<id>`, the spec mounted as in
  [the local flow](../integration-2026-11-01/local-flow.md#repeat-the-screenshots)).

## EC2 (`ec2/`)

Instance `i-076cafd377fb62573`, up 19:00:05Z, down 19:30:40Z (30.5 min; the budget guard
accepted `up`). `SRE_OTEL_MODE=aws`, project `sre-ec2cat`, model `anthropic/claude-haiku-5.5` on
provider `anthropic`, fake Telegram not started, approvals through the API as `demo-human`.

| Step | UTC |
| --- | --- |
| `up` | 19:00:05 |
| Store answers through `connect` | 19:06:38 |
| `prepare-mcp` (listener installed) | 19:06:46–19:07:28 |
| `connect-mcp` ready on the first try, subnets `10.231.0.0/24` and `10.231.1.0/24` picked | 19:07:58 |
| `setup_sre.py` (executor and console started; `/app/` answers 200) | 19:08:03–19:09:14 |
| `checks` against the real listener: all pass (`checks.json`) | 19:09:20 |
| **`fail`** (`paymentUnreachable`) | **19:09:31** |
| Incident on `checkout` declared by Grafana's alert | 19:14:36 (+5 min 05 s) |
| Proposal `flag.set paymentUnreachable=off` on `checkout` (real model) | 19:15:08 (+5 min 37 s) |
| API approval → executor receipt `exe_1b7fe1966b715f68` (`flag_set`), incident `verifying` | 19:15:15–19:15:16 |
| `checkout` alert resolved by Grafana | 19:16:30 (74 s after the approval) |
| **`fail --flag paymentFailure`** | **19:17:11** |
| `payment` and `checkout` episodes start | 19:19:30 |
| New investigation of the `payment` incident (see below) | 19:27:41 |
| Proposal `flag.set paymentFailure=off` on `payment` (real model) | 19:28:02 |
| API approval → receipt `exe_ce58c642f38c2bed` (`flag_set`), incident `verifying` | 19:28:10 |
| `payment` and `checkout` episodes resolved (`alerts-after-paymentFailure.txt`) | 19:29:30 (80 s after the approval) |
| `down` | 19:30:40 |

Files: `flow-paymentUnreachable.json`, `flow-paymentFailure.json` (the driver's steps),
`reasoning-paymentUnreachable.json` (hypothesis and evidence: `PaymentService/Charge` errors
inside checkout, mechanism `paymentUnreachable`), `incident.png` (the RC-2 page of the
`checkout` incident), `checks.json`.

**Read `flow-paymentFailure.json`'s step «the alert resolved» with care.** It matched the
19:09 `payment` episode, which had already resolved. The driver now only accepts episodes that
start with the fault. The real resolution is `alerts-after-paymentFailure.txt`.

### What the second fault showed

- `fail` restarts flagd, and `payment`'s flagd `EventStream` errors fired `service-error-rate`
  for `payment` at 19:09:30. The real model investigated it and asked for a human
  (`request_human`: payment's errors were in `flagd.evaluation.v2.Service/EventStream` and
  `tcp.connect`, and `paymentFailure` was already `off`). That was the right answer.
- That incident stayed open, so the `paymentFailure` alerts at 19:19:30 joined the existing
  incidents instead of opening new ones. Joining starts no investigation. A new run was started
  on the `payment` incident through the API (`POST /v1/incidents/{id}/runs`), and it proposed
  the right flag.

### Cost

14 model calls across the 3 investigations, USD 0.013667 billed, 94 046 tokens, from
`audit_events.consumption`. Two `mitigation.execute` audit events, both `success`/200.
Real-LLM runs: 3 of the 3 the brief allows. The EC2 instance ran 30.5 min of its 2 h TTL.

## Repeat

Local (no AWS), from this branch, after `scripts/bootstrap-worktree.py` and filling `.env` as
in [the local flow](../integration-2026-11-01/local-flow.md#0-one-time-setup):

```sh
export LOCAL_FLOW_DIR=/tmp/724-flow
dc() { scripts/worktree-compose -f compose.local-flow.yaml -f compose.local-flow-flags.yaml "$@"; }
mkdir -p "$LOCAL_FLOW_DIR/otel-state"
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/repo:ro" -v "$LOCAL_FLOW_DIR/otel-state:/state" \
  python:3.12-slim python -I /repo/scripts/local_flow_flags.py /state
dc up --build --wait db api web incident-console otel-flags deploy-executor
dc run --rm --no-deps -T seed python -m sre_agent.persistence.seeds --seed-mcp
dc run --rm --no-deps -T seed python scripts/provision_demo.py
K=$(grep ^DEMO_HUMAN_API_KEY .env | cut -d= -f2)
dc exec -T -e DEMO_HUMAN_API_KEY=$K api python - checks < scripts/flag_set_e2e.py > checks.json
dc exec -T otel-flags sh -c 'PATH=/tmp:$PATH python /guest/mcp_guest.py fail --flag paymentUnreachable'
echo flag:paymentUnreachable > "$LOCAL_FLOW_DIR/checkout-payment-error-rate"
dc exec -T -e DEMO_HUMAN_API_KEY=$K -e DECIDE=api api python - flow < scripts/flag_set_e2e.py > flow.json
dc --profile e2e down -v --remove-orphans
```

EC2: `otel_ec2.py up`, `prepare-mcp`, `connect-mcp --network <net> --intake-url
http://127.0.0.1:<API_PORT>/v1/alert-intake/grafana` (kept running), `setup_sre.py --env-file
<aws env>`, then the same `checks` and `flow` commands through
`docker compose -p <SRE_SETUP_PROJECT> -f compose.yaml -f compose.mcp.yaml -f
$DEMO_STATE_DIR/sre-setup/<project>.json exec api …`, `otel_ec2.py fail`, and `down`.
