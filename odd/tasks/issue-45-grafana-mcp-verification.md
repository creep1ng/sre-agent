# Issue 45: Governed Grafana MCP Verification

## Objective

Make gateway-only metric/log consultation, MCP isolation, and a repeatable failure-signal-reset check reproducible and honestly evidenced for issue #45.

## Problem and Why

The integrated demo can query Grafana MCP directly, while the gateway has governed discovery and invocation. Neither path alone proves that the real harness obtains both signals only through the gateway or that denial, network isolation, and evidence sanitization hold together.

## Scope and Constraints

- Reuse the pinned demo and published MCP contract; do not rebuild OTel or the gateway runtime.
- Use only `query_prometheus` and `query_elasticsearch` via the gateway public API.
- Keep the MCP/provider token out of the harness and all evidence; derive only bounded, safe signal summaries.
- Never treat a healthy service check as proof of a failure signal.
- Do not claim total isolation if Grafana Admin, proxy, host-port, or other bypass remains reachable.
- Keep real-container evidence distinct from simulated transport tests.
- The user authorized temporary EC2 execution in AWS account `108782077951`, region `us-east-1`, with the `otel-demo` profile, including SSM transfer, demo/gateway/MCP deployment, and CA1–CA8 fail/reset checks. No PR, merge, or unrelated AWS resource operation is authorized.
- The live GitHub Project #8 item is the issue-scope authority; it remains Todo with CA1–CA8 in scope.
- Follow the revised `AGENTS.md`: this is an academic tool for independent freelancers, not production SRE hardening. Prefer one repeatable E2E test over isolated or change-detector tests, and use only real evidence or exact reproduction instructions.

## Authorized Scope

- Focused harness probes and signal verification under `scripts/`
- Focused tests under `tests/`
- Related demo Compose and operator documentation under `compose*.yaml` and `docs/` only when required by the probes
- This task document

## Testing route

- The prior strict-TDD setting was tied to an older `AGENTS.md`; current instructions prefer E2E and prohibit writing unit tests after code. The live harness and proxy probes are the RED/GREEN behavior checks for the observed network gap.
- Run the existing Compose `harness` container on the dedicated EC2. Local worktree Compose remains reserved for collision-free controlled checks. Do not substitute controlled tests for real MCP evidence.

## Tasks

- [x] **MCP45-1 — Prove governed access from the harness**
  - Add a harness-side gateway probe for filtered discovery, allowed metric/log queries with source and window, denied known-ID invocation, and an upstream counter/audit witness. Start with an observed failing test.
  - Acceptance: only public gateway routes are called, the denied path has an observed upstream delta of zero, and summaries contain no raw operational bodies or credentials.
- [x] **MCP45-2 — Prove isolation and safe failures**
  - Add name/IP/port/proxy bypass and token-absence probes from the actual harness network, plus synthetic-marker and timeout/failure assertions without raw-body publication. Start with an observed failing test.
  - Acceptance: unsafe reachable paths or leakage are explicit failures; no uncontracted retry or fallback is introduced.
- [x] **MCP45-3 — Verify two complete signal cycles**
  - Add an explicit signal checker tied to the published Prometheus/OpenSearch queries and run fail → signal observation → reset → measured baseline twice. Start with an observed failing test.
  - Acceptance: signal and baseline are asserted separately from availability, with safe time windows and provenance.
- [ ] **MCP45-4 — Record acceptance evidence**
  - Document pinned versions, SHA, containerized commands, environment, safe observed outputs, and CA1–CA8 mapping. Run real-container checks only when an isolated demo and test credentials are available; otherwise mark those criteria pending instead of substituting mocks.

## Applicable Checks

- Observed RED → GREEN → REFACTOR per implementation task; favor a real harness E2E test that produces a repeatable artifact
- Existing MCP contract, authorization, overlay, and demo regression tests
- `node --check` for changed JavaScript; Ruff only if Python is changed
- `git diff --check` and structural review of network/credential boundaries
- Real harness/container probes and two demo cycles, with unavailable checks stated explicitly

## Progress

- 2026-10-13 correlated-denial follow-up, before isolated orchestration code: stale `ready`/`go` markers could release the wrong request; a barrier timeout could leave the denial unexecuted; a token or method mismatch could place the barrier on an allowed request; a counter on the wrong namespace/interface could falsely stay zero; ambient traffic could inflate the denied interval; a witness with a different request ID could be incorrectly paired; the harness could lack marker-directory permission; and reconciliation might accidentally issue another network request. Use a fresh private marker directory, bounded wait, observed counter increase during this same probe's allowed metric/log calls, a counter snapshot only after those calls settle, a matching denied request ID, offline reconciliation, and explicit cleanup.
- 2026-10-13 follow-up, before isolated counter/fixture work: failure modes to distinguish explicitly: counter endpoint unreachable (zero requests/503), early response (not a timeout), duplicate HTTP POSTs from retry/fallback (count >1), counting TCP segments instead of HTTP requests, stale gateway session/endpoint, leaked header/body/marker in counter output, or an override/container left active after the check. For the snapshot fixture: no persisted snapshot, absent `run.read` grant (403), unrelated marker never entering persisted state (tautology), marker in a legitimately public field (expected exposure), or projected error/metadata exposing a private marker. A controlled fixture must not be described as the real #51 MCP-to-incident data path.
- 2026-10-13 direct-link follow-up, before capture code: an absent/wrong bridge or blind capture could yield zero even with live traffic; a cold MCP session could make initialize/notification/tool-call look like retries; TCP retransmission could overcount one HTTP request; IP/TCP options or truncated packets could hide the request line; another client's traffic could contaminate the count; a packet dump could expose the bearer token; a paused MCP might not be restored. The capture therefore needs an observed positive control, endpoint/IP filtering, unique TCP sequence per POST, metadata-only output, a warmed session, and unconditional unpause/health verification.

- The earlier local phase rebased onto `6eb5422` for PR #376 instructions and consulted live GitHub Project #8. It added the focused gateway/boundary/signal probes, controlled E2E checks and the operator runbook. The worktree-only boundary probe was honestly `unverified` because MCP had no published port. The 1,690-line initial dirty candidate was already above the repository's 400-line PR threshold, so no PR or exception was assumed.
- 2026-10-13: STS verified `arn:aws:iam::108782077951:user/OTelDemoOperator`; temporary EC2 `i-0b0ae459347701439` was absent before launch, created with an absolute expiry, and bootstrapped. The base SHA plus #45 delta were transferred by SSM with checksum verification. The pinned demo verified 26 running containers and the governed gateway became healthy. No shared local Docker stack was changed.
- MCP45-1: The first live probe exposed incorrect smoke fixtures (`up` absent in Prometheus and JSON query rejected by OpenSearch). The corrected metric and Lucene checkout query returned one real vector and one real log via public gateway routes, with two governed discovery IDs. A separate restricted known-ID call from harness returned 403; MCP RX-byte counter stayed 72504 before/after and metadata-only audit matched `mcp.invoke:authorization:denied:403`. That witness belonged to the isolated request, not the earlier all-in-one probe; the later same-probe proof below resolves this gap.
- MCP45-2: A live RED found the harness could read the host-published Grafana datasource API (HTTP 200), bypassing the gateway. The versioned `mcp-consumer` internal network kept gateway HTTP 200 while blocking MCP name/both direct IPs and Grafana proxy name/IP/four host routes. Docker reported no MCP published port; the boundary probe's explicit observed-absence mode passed after an E2E RED→GREEN. MCP `--disable-write` and its 10-tool read-only inventory were observed. Grafana anonymous Admin and host proxy remain an explicit risk, never total isolation.
- Initial MCP45-2 marker/failure checks: A live synthetic marker produced normalized 422/502 without appearing in public responses, four container logs, 63 audit rows or saved evidence. Real stopped/paused MCP yielded normalized 503/504; the pause timed out after 30.2 s, and the demo recovered. At that point incident snapshot/context/event tables contained zero rows and no independent HTTP-attempt counter had been captured; the follow-up below addresses both limits.
- 2026-10-13 CA6/CA7 follow-up: On the same EC2, the original synthetic MCP-error marker was deliberately inserted as a **private** incident `evidence` value, then a real runtime transition persisted snapshot version 1. After two missing admin resources/grants were bootstrapped as isolated test fixtures (first governed provision attempt 403/403), the governed catalog and `run.read` grant calls returned 201/201. The authorized populated public snapshot, detail and timeline each returned HTTP 200 without the marker; the private snapshot did contain it. Four logs, audit, and 25 saved evidence files remained marker-free. This verifies the public projection under an adversarial fixture, not the full #51 MCP-result-to-incident ingestion path or private-state redaction.
- 2026-10-13 CA7 follow-up: A controlled hanging HTTP upstream independently counted one POST for a normalized 504 at 30.27 s. A separate counting reverse proxy connected to the **real paused Grafana MCP** and independently counted one POST for another normalized 504 at 31.04 s. Both responses had only `error`, `request_id`, `retryable`; no token/raw body. The proxy-mediated count is not packet accounting on the unmodified direct link. Both counters were removed, MCP unpaused, API restored to `http://grafana-mcp:8000/mcp`, and `demo_env.py verify` passed.
- 2026-10-13 direct-link continuation: The existing AWS demo helper confirmed the authorized EC2 identity/status. Its `connect` cannot forward MCP's internal port by design, so scoped SSM ran the real gateway→MCP path inside that instance without exposing port 8000. A first packet capturer bound only to the Docker bridge was blind: metric HTTP 200 but zero captured packets; this **failed positive control** was rejected, not recorded as zero upstream. Capturing across host interfaces with exact API/MCP IP and port filters plus TCP-sequence deduplication then saw three HTTP POST starts on a cold, successful metric request (200/vector count 1), and **one** POST on a warm real-MCP pause timeout (504 after 30.81 s, normalized fields only). MCP was unpaused and demo `verify` passed. The three cold-session method identities are an inference from source sequence, not captured JSON-RPC bodies. A subsequent real harness probe returned governed metric/log HTTP 200 with one result each and filtered discovery; its own denied-request witness was still `pending` (`upstream_delta=null`), so it was not reconciled to the earlier separate witness.
- 2026-10-13 correlated-denial completion: A first synchronized run obtained the same probe's denied request `d46d822e-8bc0-4091-92bc-808182c5462d` and positive-controlled MCP netns RX bytes 94328→94328, but failed only at missing offline staging directory; a separate offline retry reconciled that matching ID to `pass`. The corrected dated E2E worktree artifact `docs/evidence/issue-45-correlated-denial-2026-10-13.sh` then passed end-to-end on the real Compose harness. Its allowed metric/log calls both returned 200 and advanced MCP netns RX 95402→101124 (+5722), proving the counter was live. After a fresh private barrier, the same probe's restricted request `268a0e1d-a445-4dbd-80fb-f652b7355889` returned 403 while RX stayed 101124→101124. Matching metadata-only audit was `mcp.invoke:authorization:denied:403`, and the offline reconciler returned `pass`, exit 0, empty failures. The final sanitized JSON and SSM command ID are in the dated evidence record. This is an aggregate RX-byte witness isolated to the denied interval, not packet-level attribution.
- MCP45-3: Two real `fail → signal → reset` cycles, each with a verified baseline and a settled two-minute window, produced six sanitized reports. The offline verifier passed `cycles_verified=2`. A non-root harness could not read the private mode-0700 evidence directory; only inspected sanitized summaries were staged read-only in a harness-readable directory before verification.
- MCP45-4: The [dated live evidence record](../../docs/evidence/issue-45-live-2026-10-13.md) now maps CA1–CA8 to observed results, failures and limitations. The operator runbook records the internal harness network, absent-port handling and safe evidence staging. No committed tested candidate SHA, screenshot, PR or human acceptance exists yet.
- Engram task mirror remains pending because the runtime has not supplied an authoritative session ID for agent-attributed memory writes. Do not invent an ID or write under another session.

## Verification Evidence

- Dedicated EC2: demo helper `verify` passed; gateway API health HTTP 200; real public gateway metric/log HTTP 200; same-probe restricted-known-ID 403 plus zero MCP RX-byte delta, in-run counter positive control, matching audit, and offline reconciler `pass`; MCP/proxy boundary probes blocked from harness after network correction.
- Payment cycles: 1 failure had 21.01 checkout error calls, seven stalled orders, seven proxy 500s; 2 failure had 12.01, five, five. Baseline/reset phases had zero checkout errors and completed orders/proxy 200s. All six reports passed the offline verifier. Exact windows/counts are in the dated evidence record.
- Marker: normalized 422/502 and no marker on observed public/log/audit/evidence surfaces; follow-up persisted a marker-bearing private snapshot and received marker-free populated public snapshot/detail/timeline HTTP 200. Failure: 503/504 normalized with no token/raw body; a positive-controlled packet counter on the unmodified direct API→MCP path observed three cold-session POSTs for an allowed metric and exactly one warm-session POST for a 30.81-second 504. The dated evidence record distinguishes this from earlier controlled/proxy measurements.
- Containerized controlled HTTP/CLI E2E: four tests passed on the current behavior files. Boundary absent-port case had an observed RED (`expected 0, actual 2`) and GREEN (`1 pass`); an alternate OpenRouter-provider-secret case also had RED (`expected 1, actual 0`) and GREEN. `node --check` for changed JS and `git diff --check` passed locally.
- The first gateway fixture failed, the first baseline parser failed, the first offline verifier could not read a private mount, and a reversible `iptables` rule did not block same-bridge traffic. Each is documented with its correction in the evidence record; the rule was removed and MCP restored. Do not hide these failed attempts.

## Next Step

Keep #45 open. A populated public snapshot, the direct unmodified MCP HTTP-attempt count, and the all-in-one harness probe's own correlated denial witness are now observed; the controlled snapshot bridge is not a full MCP-result-to-incident journey. Before PR acceptance, split the >400-line dirty candidate into reviewable units or obtain explicit maintainer approval, commit a tested SHA, rerun evidence at that SHA, attach a real screenshot, and request human review. The temporary EC2 expires automatically at 2026-10-13 05:18:30 UTC unless explicitly extended.
