# Alert intake from Grafana

Midnight builds no detection. The user's Grafana evaluates the alert rules and sends what fires
to Midnight by webhook; Midnight records the alert, opens or joins an incident and starts the
investigation, with nobody looking at the console. Issue: #765.

## How it works

- `POST /v1/alert-intake/grafana` receives Grafana Alerting's webhook payload. The contact point
  sends the integration's secret as `Authorization: Bearer <secret>`. A missing or wrong secret
  gets `401` and leaves one audit event (`credentials.authenticate`, stage `authentication`),
  nothing else.
- Each alert is an **episode**, keyed by Grafana's `fingerprint` (its label set) and `startsAt`.
  A repeated delivery adds to the same episode (`received_count`); `resolved` closes it.
- A new `firing` episode joins the open incident of an episode still firing in the same
  notification group or on the same service (`triage_link`). Otherwise it declares an incident
  through the triage command (`triage_declare`), which starts the investigation run (#704); the
  dispatch runs after the response. A redelivery replays the same command and opens nothing new.
- The integration acts for one operator principal (`ALERT_INTAKE_PRINCIPAL_ID`, default
  `demo-human`), which needs the triage and run grants the console uses (`scripts/provision_demo.py`
  gives them). The triage decision records `decision_origin: external_automatic` and
  `responsible_system: grafana`, never a manual decision. Without the grants the episode stays in
  the inbox as `new` for the operator.
- `GET /v1/alerts` lists the episodes: firing ones, then those resolved in the last day, each
  with its triage status and incident. The hand-written gateway rule is gone.

Configuration: `ALERT_INTAKE_GRAFANA_SECRET` (empty leaves the route unmounted) and
`AUDIT_HMAC_KEY` on the API; `ALERT_INTAKE_URL` and the same secret in Grafana's environment.

## Episode model

`incident.alert_episodes` (migration `20261030_01`), one row per episode, for consumers such as
the chat channel (#766) and the interruption budget (#771):

| Column | Meaning |
| --- | --- |
| `episode_id` | The alert id the inbox and triage use, `alt-<service>-<hash>` |
| `source`, `fingerprint`, `starts_at` | Unique identity of the episode |
| `rule`, `service`, `severity`, `labels` | `alertname`, `service_name`, `severity` (`sev1`–`sev4`, default `sev3`) and every label |
| `status`, `resolved_at` | `firing` or `resolved`; a resolved episode never fires again, the next firing is a new episode |
| `summary` | The rule's `summary` and `description` annotations at the first delivery |
| `group_key`, `received_count`, `first_received_at`, `last_received_at` | Delivery bookkeeping |
| `incident_id`, `investigation_run_id` | The incident it opened or joined, and the run it started (null when it joined) |

Whether it declared or joined is the triage decision in `alert_triage` (same id).

## Rules

`demo/grafana/alerting/midnight.yaml` provisions the contact point and three generic rules,
which the demo's Grafana loads beside upstream's provisioning (`compose.demo.yaml`):

| Rule | Signal | Covers |
| --- | --- | --- |
| `service-error-rate` | span error ratio per `service_name` over 2 min > 5% | `paymentFailure`, `paymentUnreachable`, `cartFailure`, `productCatalogFailure`, `adFailure`, `recommendationCacheFailure`, `failedReadinessProbe` |
| `service-latency-p95` | p95 of server spans per `service_name` over 2 min > 2000 ms for 1 min | `imageSlowLoad`, `intlShippingSlowdown`, `adHighCpu`, `adManualGc`, `emailMemoryLeak` |
| `sre-checkout-orders-error-rate` | 5xx share of `sre-checkout` orders over 30 s > 10% | the broken `sre-checkout` 1.5.0 release (#721) |

The flag list is the scenario bank of `docs/product-direction-2026-10-28.md`; which flags each
rule actually catches is verified only for the runs recorded in the PR evidence.

## Local end-to-end run

`compose.alert-intake.yaml` adds Grafana 13.1.0 with the same file, a Prometheus 3.13.1 that
receives OTLP with the store's labels, `sre-checkout`, and the runner
`scripts/alert_intake_e2e.py`, which relays Grafana's deliveries to the API and checks intake,
replay, `401` and `resolved`. From a worktree with `.env` from `.env.example`:

```sh
C="scripts/worktree-compose -f compose.alert-intake.yaml --profile alert-intake"
$C up -d --build --wait db api
$C -f /tmp/compose.seed.yaml run --rm --no-deps -T seed python -m sre_agent.persistence.seeds --seed-mcp
$C -f /tmp/compose.seed.yaml run --rm --no-deps -T seed python scripts/provision_demo.py
$C up -d --build prometheus sre-checkout grafana
ALERT_INTAKE_E2E_USER="$(id -u):$(id -g)" ALERT_INTAKE_ARTIFACTS=/tmp/765 $C up -d --build --no-deps alert-intake-e2e
# when the runner logs READY:
DEMO_CHECKOUT_VERSION=1.5.0 $C up -d --build --no-deps sre-checkout
# when it logs RESET:
DEMO_CHECKOUT_VERSION=1.4.0 $C up -d --build --no-deps sre-checkout
$C logs -f alert-intake-e2e   # ends in PASS or FAIL; /tmp/765/alert-intake-e2e.json
$C down -v --remove-orphans
```

`/tmp/compose.seed.yaml` mounts `scripts/` into the seed service and passes `AUDIT_HMAC_KEY`, as
`scripts/run_real_journeys.sh` does.

The EC2 run adds `compose.alert-intake.ec2.yaml`: Grafana runs in the host network and queries
the store's Prometheus through `scripts/otel_ec2.py connect --remote-port 9090`; the operator
sets `paymentFailure` in flagd-ui (`connect --remote-port 8080`, path `/feature`) after writing
the instant to `<artifacts>/injected-at`.
