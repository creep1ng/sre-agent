# Issue 45 P7: direct-target boundary slice

**Evidence kind:** controlled HTTP/CLI fixtures only. **Route:** delegated direct.
Base: P6 `db4b00962fd4f925641fc3ef3b9ddb309378e582`; no commit or publication yet.

The CLI now checks only supplied service-name, IP and published HTTP(S) origins using
unauthenticated GET `/healthz`, manual redirects, cancelled response bodies, and
allowlisted `{kind,status,http_status}` summaries. Any HTTP response fails (exit 1);
blocked, missing or invalid inventory stays `unverified` (exit 2). Coverage is
`supplied-targets-only`; `full_boundary` is always `pending`.

Test-first RED against an isolated copy of the exact base source completed 0/5 tests:
the legacy CLI exited 0 for missing, blocked and invalid inventories where the new
contract requires exit 2, and did not report the supplied reachable fixture (exit 1).
Capture: `/tmp/issue45-p7-direct-evidence/direct-red-completed.log`.

GREEN on the cached Node 22.14.0 image: P7 direct tests 5/5 and existing gateway CLI
tests 3/3, both JavaScript syntax checks passed, with network disabled and 256 MiB
memory/swap caps. Fixtures observed reachable HTTP 503 and 302 as failures, no redirect
follow, blocked/missing/invalid as unverified, seven invalid-inventory cases with zero
contact, no Authorization header, no response-marker leakage, and 15 gateway requests
with zero alternate-server calls. Captures: `direct-green.log`, `final-verification.log`
under `/tmp/issue45-p7-direct-evidence/`.

Reproduce with the pinned cached image:

```sh
docker run --pull never --network none --memory=256m --memory-swap=256m --rm \
  --tmpfs /workspace:rw,nosuid,size=512m,uid=1000,gid=1000,mode=0755 \
  -v "$PWD/tests:/source/tests:ro" -v "$PWD/scripts:/source/scripts:ro" \
  -v "$PWD/schemas:/source/schemas:ro" \
  sha256:060b50ea88cf38bb3c2b6b0bb5920f2460091056381db72d802424c5f1df697d \
  sh -c 'node --check /source/scripts/demo_mcp_probe.mjs && node --check /source/tests/test_demo_mcp_probe.mjs && node --test /source/tests/test_demo_mcp_probe.mjs && node --check /source/scripts/demo_mcp_gateway_probe.mjs && node --check /source/tests/test_demo_mcp_gateway_probe.mjs && node --test /source/tests/test_demo_mcp_gateway_probe.mjs'
```

Source SHA-256: `edb4ceaecb457b5393d400b3743b74c396a3beaa8f2b422a032b99cea7e0e5a6`;
test SHA-256: `7ad77165f40eca8175697b23887fb4e87362c624a8a68e44d3a6f286592f11d6`.
The whole candidate currently measures 385 additions + 18 deletions = 403 lines
against base `db4b00962fd4f925641fc3ef3b9ddb309378e582`, 3 over the hard gate;
no size exception is requested or claimed, so parent publication is held pending a
cohesive split decision.
No real harness/topology, proxy/admin, binding, provider-secret, marker-surface, CA4/CA5,
or total-isolation evidence is claimed. Parent-owned screenshot, independent check,
full task mirror, commit/publication/current CI, and human acceptance remain pending.
