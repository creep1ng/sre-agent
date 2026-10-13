import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const SCRIPT = resolve(fileURLToPath(new URL("../scripts/demo_mcp_gateway_probe.mjs", import.meta.url)));
const HUMAN_TOKEN = "human-secret-token";
const RESTRICTED_TOKEN = "restricted-secret-token";
const PRIVATE_MARKER = "private-operational-body";
const DENIED_REQUEST_ID = "10000000-0000-4000-8000-000000000003";
const PUBLIC_ROUTES = new Set([
  "GET /v1/mcp/discovery",
  "POST /v1/mcp/tools/query_prometheus",
  "POST /v1/mcp/tools/query_elasticsearch",
]);

test("CLI probe creates a pending report and reconciles only a matching sanitized witness", async () => {
  const calls = [];
  let deniedErrorCode = "resource_unavailable";
  let emptySignals = false;
  let gatewayFailureMode = false;
  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : null;
    const key = `${request.method} ${request.url}`;
    calls.push({ key, token: request.headers.authorization, body });
    const send = (status, payload) => {
      response.writeHead(status, { "Content-Type": "application/json" });
      response.end(JSON.stringify(payload));
    };

    if (key === "GET /v1/mcp/discovery") {
      return send(200, {
        server: { server_id: "grafana-mcp", endpoint: PRIVATE_MARKER },
        tools: [{ tool_id: "query_prometheus" }, { tool_id: "query_elasticsearch" }],
      });
    }
    if (key === "POST /v1/mcp/tools/query_prometheus" && request.headers.authorization === `Bearer ${RESTRICTED_TOKEN}`) {
      return send(403, {
        error: { code: deniedErrorCode, message: PRIVATE_MARKER },
        request_id: DENIED_REQUEST_ID,
      });
    }
    if (key === "POST /v1/mcp/tools/query_prometheus") {
      if (gatewayFailureMode) {
        return send(504, {
          error: { code: "upstream_timeout", message: PRIVATE_MARKER },
          request_id: "10000000-0000-4000-8000-000000000004",
        });
      }
      return send(200, {
        result_type: "vector",
        result: emptySignals ? [] : [{ metric: { marker: PRIVATE_MARKER } }],
        warnings: [],
      });
    }
    if (key === "POST /v1/mcp/tools/query_elasticsearch") {
      if (gatewayFailureMode) {
        return send(503, {
          error: { code: "upstream_unavailable", message: PRIVATE_MARKER },
          request_id: "10000000-0000-4000-8000-000000000005",
        });
      }
      return send(200, {
        total: emptySignals ? 0 : 1,
        documents: emptySignals ? [] : [{ message: PRIVATE_MARKER }],
        warnings: [],
      });
    }
    return send(404, { error: { code: PRIVATE_MARKER, message: PRIVATE_MARKER } });
  });

  await new Promise((resolveListen) => server.listen(0, "127.0.0.1", resolveListen));
  const address = server.address();
  assert.ok(address && typeof address === "object");
  const workspace = await mkdtemp(join(tmpdir(), "mcp45-probe-"));
  const reportFile = join(workspace, "pending-report.json");
  const witnessFile = join(workspace, "witness.json");
  const environment = {
    ...process.env,
    MCP_GATEWAY_URL: `http://127.0.0.1:${address.port}`,
    DEMO_HUMAN_API_KEY: HUMAN_TOKEN,
    RESTRICTED_HARNESS_API_KEY: RESTRICTED_TOKEN,
  };
  const runCli = (args = [], env = environment) => new Promise((resolveCli, rejectCli) => {
    const child = spawn(process.execPath, [SCRIPT, ...args], {
      cwd: process.cwd(),
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk) => { stdout += chunk; });
    child.stderr.setEncoding("utf8").on("data", (chunk) => { stderr += chunk; });
    const timeout = setTimeout(() => child.kill("SIGKILL"), 10_000);
    child.on("error", rejectCli);
    child.on("close", (status, signal) => {
      clearTimeout(timeout);
      resolveCli({ status, signal, stdout, stderr });
    });
  });

  try {
    const probe = await runCli();
    assert.equal(probe.status, 2, probe.stderr || probe.stdout);
    const pending = JSON.parse(probe.stdout);
    await writeFile(reportFile, `${JSON.stringify(pending)}\n`, { mode: 0o600 });
    assert.equal(pending.phase, "gateway-probe");
    assert.equal(pending.status, "pending");
    assert.equal(pending.denied.request_id, DENIED_REQUEST_ID);
    assert.equal(pending.denied.upstream_delta, null);
    assert.deepEqual(pending.discovery.tools, ["query_elasticsearch", "query_prometheus"]);
    assert.deepEqual(calls.map((call) => call.key), [
      "GET /v1/mcp/discovery",
      "POST /v1/mcp/tools/query_prometheus",
      "POST /v1/mcp/tools/query_elasticsearch",
      "POST /v1/mcp/tools/query_prometheus",
    ]);
    assert.ok(calls.every((call) => PUBLIC_ROUTES.has(call.key)));
    assert.equal(calls[1].body.datasource_uid, "webstore-metrics");
    assert.equal(calls[2].body.datasource_uid, "webstore-logs");
    assert.equal(calls[2].body.start_time, "now-5m");
    assert.equal(calls[2].body.end_time, "now");

    await writeFile(witnessFile, `${JSON.stringify({
      kind: "upstream-counter",
      source: "mcp_tool_calls_total",
      request_id: DENIED_REQUEST_ID,
      before: 12,
      after: 12,
    })}\n`, { mode: 0o600 });
    const requestCount = calls.length;
    const reconciled = await runCli(["--reconcile", reportFile, "--witness", witnessFile]);
    assert.equal(reconciled.status, 0, reconciled.stderr || reconciled.stdout);
    const accepted = JSON.parse(reconciled.stdout);
    assert.equal(accepted.status, "pass");
    assert.equal(accepted.metric.source, "webstore-metrics");
    assert.equal(accepted.metric.window, "instant@now");
    assert.equal(accepted.logs.source, "webstore-logs");
    assert.equal(accepted.logs.window, "now-5m..now");
    assert.equal(accepted.denied.upstream_delta, 0);
    assert.equal(calls.length, requestCount, "offline reconciliation must not call the gateway");

    const changedWitness = JSON.parse(await readFile(witnessFile, "utf8"));
    changedWitness.request_id = "10000000-0000-4000-8000-000000000099";
    await writeFile(witnessFile, JSON.stringify(changedWitness), { mode: 0o600 });
    const mismatched = await runCli(["--reconcile", reportFile, "--witness", witnessFile]);
    assert.equal(mismatched.status, 1);
    assert.ok(JSON.parse(mismatched.stdout).failures.includes("upstream_witness_mismatch"));
    assert.equal(calls.length, requestCount);

    emptySignals = true;
    const empty = await runCli();
    const emptyReport = JSON.parse(empty.stdout);
    assert.equal(empty.status, 1);
    assert.ok(emptyReport.failures.includes("metric_signal_missing"));
    assert.ok(emptyReport.failures.includes("log_signal_missing"));

    emptySignals = false;
    deniedErrorCode = PRIVATE_MARKER;
    const unsafeError = await runCli();
    const safeReport = JSON.parse(unsafeError.stdout);
    assert.equal(safeReport.denied.error_code, null);
    assert.ok(!unsafeError.stdout.includes(PRIVATE_MARKER));
    assert.ok(!unsafeError.stdout.includes(HUMAN_TOKEN));
    assert.ok(!unsafeError.stdout.includes(RESTRICTED_TOKEN));

    deniedErrorCode = "resource_unavailable";
    gatewayFailureMode = true;
    const failures = await runCli();
    const failureReport = JSON.parse(failures.stdout);
    assert.equal(failureReport.metric.error_kind, "upstream_timeout");
    assert.equal(failureReport.logs.error_kind, "upstream_unavailable");
    assert.ok(!failures.stdout.includes(PRIVATE_MARKER));
  } finally {
    server.closeAllConnections?.();
    await new Promise((resolveClose) => server.close(resolveClose));
    await rm(workspace, { recursive: true, force: true });
  }
});
