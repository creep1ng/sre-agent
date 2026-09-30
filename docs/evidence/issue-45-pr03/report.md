# Issue 45 P4: controlled gateway query evidence

**Primary evidence kind: controlled integration.** Loopback HTTP fixtures exercised
the CLI and gateway-shaped requests; this is not a live Grafana/MCP integration,
CA1 acceptance, or an independently observed upstream invocation.

Base: `9eb3eb3dd3d55facfcd28d35490f85fedb95ac10`. Parent will bind the tested
candidate SHA after finalization. Pinned harness image:
`sha256:060b50ea88cf38bb3c2b6b0bb5920f2460091056381db72d802424c5f1df697d`
(Node v22.14.0, existing cache; no build or pull).

Source SHA-256: `d6ca8ffd15ce609f3cc8a6f56f907cfba0076df2c76cdd7151fcb88f0cd35a0a`.
Test SHA-256: `ae917a52057545eb823ca25d354b39284da2418c2ca79725dd9d9ac71bdfb0d7`.

## Reproduction

No live credentials, `.env`, API, database, demo, or provider are needed. The
container is isolated with `--network none`; Node's fixture server and spawned
CLI share the same container loopback. The project inputs and tests are read-only.

```sh
docker run --pull never --network none --rm \
  --tmpfs /workspace:rw,nosuid,size=512m,uid=1000,gid=1000,mode=0755 \
  -v "$PWD/tests:/source/tests:ro" -v "$PWD/scripts:/source/scripts:ro" \
  -v "$PWD/schemas:/source/schemas:ro" \
  sha256:060b50ea88cf38bb3c2b6b0bb5920f2460091056381db72d802424c5f1df697d \
  node --test /source/tests/test_demo_mcp_gateway_probe.mjs
```

## Observed results

- Pre-source observed RED: 0/2 passed; the report-phase assertion saw
  `gateway-discovery` instead of `gateway-query-smoke`, and the redirect fixture
  saw 6 rather than 12 expected gateway requests. This was observed before the
  first source edit. A later baseline replay against the original probe also
  failed 0/2; its private capture is not presented as contemporaneous evidence.
- GREEN after source: 2/2 passed under the reviewed networkless Compose overlay;
  the exact `docker run` reproduction above also passed 2/2.
- Valid fixture requests were one filtered discovery GET, exact Prometheus and
  Lucene log POST payloads, then one restricted-discovery GET. Report summaries
  included only configured source/window/status/error/count fields. A successful
  fixture run is `pending` because no upstream witness is present.
- Empty metric and log results and a 504 `upstream_timeout` produced bounded
  failures. Redirect fixture attempts left the alternate server at 0 requests;
  each of three CLI invocations made four expected gateway calls (12 total).
- Synthetic tokens, response markers and raw operational bodies were absent from
  serialized CLI output. Invalid configuration made no gateway requests.

The initial Compose attempt could not allocate a runtime network (Docker reported
that all predefined address pools were subnetted). The reviewed private overlay
used `network_mode: none` and did not alter Docker pools; the public reproduction
uses the equivalent explicit `docker run --network none` boundary.

No screenshot was produced: the parent-reported isolated, sandboxed Playwright
capture container failed at OCI startup before Node/rendering, so no PNG exists.
Required screenshot, exact tested source/test
hash binding, independent review, hosted CI and human acceptance remain pending.
CA1–CA8 remain open: fixtures prove request/summary behavior only, not real query
results, full redaction, isolation, upstream counters, or signal cycles.

Parent reran the current source/test hashes above: 2/2 passed with hashes unchanged.
Earlier independent 2/2 used the same source and a pre-formatting test hash; it is
historical rather than exact-current-test proof. This candidate remains local and
partial until screenshot, hosted CI, public binding and human review exist.

Final labels now describe gateway smoke queries, not invocation-free discovery.
The parent reran 2/2 after this label-only correction; source logic was unchanged.
