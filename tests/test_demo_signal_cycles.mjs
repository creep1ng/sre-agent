import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const SCRIPT = resolve(fileURLToPath(new URL("../scripts/demo_signal_cycles.mjs", import.meta.url)));
const TOKEN = "controlled-human-token";
const MARKER = "synthetic-private-upstream-body";
const PUBLIC_ROUTES = new Set([
  "POST /v1/mcp/tools/query_prometheus",
  "POST /v1/mcp/tools/query_elasticsearch",
]);

const series = (label, value, name) => ({
  metric: { [label]: name },
  value: [1, String(value)],
});

function payloadFor(state, body) {
  if (body.datasource_uid === "webstore-metrics") {
    const failed = state === "failure";
    if (body.expr.includes('service_name=~')) {
      return {
        result_type: "vector",
        result: [
          series("service_name", failed ? 12 : 0, "checkout"),
          series("service_name", failed ? 24 : 0, "frontend"),
          series("service_name", failed ? 12 : 0, "frontend-proxy"),
          series("service_name", 0, "payment"),
        ],
        warnings: [MARKER],
      };
    }
    return {
      result_type: "vector",
      result: [
        series("span_name", failed ? 4 : 0, "oteldemo.CheckoutService/PlaceOrder"),
        series("span_name", failed ? 4 : 0, "oteldemo.PaymentService/Charge"),
      ],
      warnings: [MARKER],
    };
  }

  const failed = state === "failure";
  const reset = state === "reset";
  const count = failed ? 4 : 4;
  const docs = [];
  for (let index = 1; index <= count; index += 1) {
    const traceId = `${state}-${index}`;
    docs.push({ _source: { resource: { service: { name: "checkout" } }, body: "[PlaceOrder]", traceId } });
    if (!failed && (state !== "reset" || index < count)) {
      docs.push({ _source: { resource: { service: { name: "checkout" } }, body: "payment went through", traceId } });
      docs.push({ _source: { resource: { service: { name: "checkout" } }, body: "order placed", traceId } });
    }
  }
  if (body.query.includes("frontend-proxy")) {
    for (let index = 0; index < 4; index += 1) {
      docs.push({ _source: { body: `"POST /api/checkout HTTP/1.1" ${failed ? "500" : "200"} ` } });
    }
  }
  return { total: docs.length, documents: docs, warnings: [MARKER] };
}

test("gateway CLI captures and verifies two documented fail-signal-reset cycles", async () => {
  const calls = [];
  let state = "baseline";
  const server = createServer(async (request, response) => {
    const chunks = [];
    for await (const chunk of request) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    const route = `${request.method} ${request.url}`;
    calls.push({ route, auth: request.headers.authorization, body });
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(JSON.stringify(payloadFor(state, body)));
  });
  await new Promise((resolveListen) => server.listen(0, "127.0.0.1", resolveListen));
  const address = server.address();
  assert.ok(address && typeof address === "object");
  const workspace = await mkdtemp(join(tmpdir(), "mcp45-signal-cycles-"));
  const snapshots = [];
  const environment = {
    ...process.env,
    MCP_GATEWAY_URL: `http://127.0.0.1:${address.port}`,
    DEMO_HUMAN_API_KEY: TOKEN,
  };
  const runCli = (args) => new Promise((resolveCli, rejectCli) => {
    const child = spawn(process.execPath, [SCRIPT, ...args], {
      cwd: process.cwd(), env: environment, stdio: ["ignore", "pipe", "pipe"],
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
    for (const cycle of [1, 2]) {
      for (const phase of ["baseline", "failure", "reset"]) {
        state = phase;
        const settledSince = new Date(Date.now() - 151_000).toISOString();
        const result = await runCli([
          "capture", "--cycle", String(cycle), "--phase", phase,
          "--settled-since", settledSince,
        ]);
        assert.equal(result.status, 0, result.stderr || result.stdout);
        const report = JSON.parse(result.stdout);
        assert.equal(report.schema, "sre-agent.mcp45-3-signal-capture/v1");
        assert.equal(report.cycle, cycle);
        assert.equal(report.phase, phase);
        assert.equal(report.status, "observed");
        assert.equal(report.metric.source, "webstore-metrics");
        assert.equal(report.metric.window, "increase(...[2m]) @ now");
        assert.equal(report.logs.source, "webstore-logs/otel-logs-*");
        assert.equal(report.logs.window, "now-2m..now");
        assert.ok(report.settled_for_seconds >= 150);
        const path = join(workspace, `cycle-${cycle}-${phase}.json`);
        await writeFile(path, `${JSON.stringify(report)}\n`, { mode: 0o600 });
        snapshots.push(path);
        assert.ok(!result.stdout.includes(MARKER));
        assert.ok(!result.stdout.includes(TOKEN));
      }
    }

    assert.ok(calls.every(({ route, auth }) => PUBLIC_ROUTES.has(route) && auth === `Bearer ${TOKEN}`));
    assert.equal(calls.length, 24, "six captures issue two metric and two log queries each");
    assert.ok(calls.every(({ body }) => body.end_time === "now"));
    const documentedMetricQueries = [
      'sum by (service_name) (increase(traces_span_metrics_calls_total{status_code="STATUS_CODE_ERROR", service_name=~"frontend-proxy|frontend|checkout|payment"}[2m]))',
      'sum by (span_name) (increase(traces_span_metrics_calls_total{status_code="STATUS_CODE_ERROR", service_name="checkout"}[2m]))',
    ];
    assert.deepEqual(
      calls.filter(({ body }) => body.datasource_uid === "webstore-metrics").map(({ body }) => body.expr),
      Array.from({ length: 6 }, () => documentedMetricQueries).flat(),
    );
    assert.ok(calls.filter(({ body }) => body.datasource_uid === "webstore-logs").every(({ body }) =>
      body.start_time === "now-2m" && body.index === "otel-logs-*"));
    assert.ok(calls.some(({ body }) => body.query === "resource.service.name:checkout"));
    assert.ok(calls.some(({ body }) => body.query === 'resource.service.name:"frontend-proxy" AND body:*checkout*'));

    const verified = await runCli(["verify", ...snapshots]);
    assert.equal(verified.status, 0, verified.stderr || verified.stdout);
    const summary = JSON.parse(verified.stdout);
    assert.equal(summary.status, "pass");
    assert.equal(summary.cycles_verified, 2);
    assert.deepEqual(summary.cycles.map((cycle) => cycle.phases), [
      ["baseline", "failure", "reset"], ["baseline", "failure", "reset"],
    ]);
    assert.ok(!verified.stdout.includes(MARKER));

    const failurePath = snapshots[1];
    const failure = JSON.parse(await readFile(failurePath, "utf8"));
    failure.metric.checkout_errors = 0;
    await writeFile(failurePath, JSON.stringify(failure), { mode: 0o600 });
    const invalid = await runCli(["verify", ...snapshots]);
    assert.equal(invalid.status, 1);
    assert.ok(JSON.parse(invalid.stdout).failures.includes("cycle_1_failure_signal_missing"));
  } finally {
    server.closeAllConnections?.();
    await new Promise((resolveClose) => server.close(resolveClose));
    await rm(workspace, { recursive: true, force: true });
  }
});
