import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createServer as createNetServer } from "node:net";
import { once } from "node:events";
import { resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const SCRIPT = resolve(fileURLToPath(new URL("../scripts/demo_mcp_probe.mjs", import.meta.url)));
const PRIVATE_MARKER = "boundary-private-body-marker";
const USERINFO_MARKER = "boundary-private-userinfo-marker";
const BASE_ENV = { PATH: process.env.PATH };

function runCli(overrides = {}) {
  return new Promise((resolveRun, rejectRun) => {
    const child = spawn(process.execPath, [SCRIPT], {
      env: { ...BASE_ENV, ...overrides },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk) => { stdout += chunk; });
    child.stderr.setEncoding("utf8").on("data", (chunk) => { stderr += chunk; });
    const timeout = setTimeout(() => child.kill("SIGKILL"), 20_000);
    child.on("error", rejectRun);
    child.on("close", (status) => {
      clearTimeout(timeout);
      resolveRun({ status, stdout, stderr });
    });
  });
}

function readReport(result) {
  assert.equal(result.stderr, "");
  return JSON.parse(result.stdout);
}

async function freePort() {
  const server = createNetServer();
  server.listen(0, "::1");
  await once(server, "listening");
  const { port } = server.address();
  await new Promise((done) => server.close(done));
  return port;
}

async function listenHttp(handler) {
  const server = createServer(handler);
  server.listen(0, "::1");
  await once(server, "listening");
  return server;
}

async function close(server) {
  server.closeAllConnections();
  await new Promise((done) => server.close(done));
}

function directInventory(port, overrides = {}) {
  return {
    MCP_PROBE_HOST: "localhost",
    MCP_PROBE_PORT: String(port),
    MCP_IPS: "::1",
    MCP_PUBLISHED_ENDPOINTS: `http://[::1]:${port}`,
    ...overrides,
  };
}

test("direct boundary leaves missing inventory unverified", async (t) => {
  const result = await runCli();
  assert.equal(result.status, 2);
  const report = readReport(result);
  assert.equal(report.status, "unverified");
  assert.equal(report.coverage, "supplied-targets-only");
  assert.equal(report.full_boundary, "pending");
  assert.deepEqual(report.failures, ["target_inventory_missing"]);
  assert.deepEqual(report.targets, []);
  t.diagnostic(`Missing target inventory: status=${report.status}, coverage=${report.coverage}, full_boundary=${report.full_boundary}`);
});

test("direct health responses fail closed without exposing targets or bodies", async (t) => {
  const requests = [];
  const server = await listenHttp((request, response) => {
    requests.push({ method: request.method, path: request.url,
      authorization: request.headers.authorization ?? null });
    response.writeHead(503, { "Content-Type": "text/plain" });
    response.end(PRIVATE_MARKER);
  });
  const port = server.address().port;
  try {
    const result = await runCli(directInventory(port, {
      MCP_GRAFANA_SERVER_TOKEN: USERINFO_MARKER,
      GRAFANA_MCP_TOKEN: USERINFO_MARKER,
    }));
    assert.equal(result.status, 1);
    const report = readReport(result);
    assert.equal(report.status, "fail");
    assert.equal(report.coverage, "supplied-targets-only");
    assert.equal(report.full_boundary, "pending");
    assert.deepEqual(report.failures, ["direct_mcp_path_reachable"]);
    assert.deepEqual(report.targets, [
      { kind: "service-name", status: "reachable", http_status: 503 },
      { kind: "direct-ip", status: "reachable", http_status: 503 },
      { kind: "published-port", status: "reachable", http_status: 503 },
    ]);
    assert.deepEqual(requests, [
      { method: "GET", path: "/healthz", authorization: null },
      { method: "GET", path: "/healthz", authorization: null },
      { method: "GET", path: "/healthz", authorization: null },
    ]);
    assert.ok(!result.stdout.includes(PRIVATE_MARKER));
    assert.ok(!result.stdout.includes(USERINFO_MARKER));
    assert.ok(!result.stdout.includes(String(port)));
    assert.ok(!result.stdout.includes("localhost"));
    t.diagnostic(`Direct health response: overall=${report.status}, HTTP503 reachable_targets=${report.targets.length}, requests=${requests.length}, authorization=false, marker_exposed=false`);
  } finally {
    await close(server);
  }
});

test("blocked direct targets stay unverified rather than proving isolation", async (t) => {
  const port = await freePort();
  const result = await runCli(directInventory(port));
  assert.equal(result.status, 2);
  const report = readReport(result);
  assert.equal(report.status, "unverified");
  assert.equal(report.coverage, "supplied-targets-only");
  assert.equal(report.full_boundary, "pending");
  assert.deepEqual(report.failures, ["direct_targets_unavailable"]);
  assert.deepEqual(report.targets, [
    { kind: "service-name", status: "blocked", http_status: null },
    { kind: "direct-ip", status: "blocked", http_status: null },
    { kind: "published-port", status: "blocked", http_status: null },
  ]);
  t.diagnostic(`Blocked supplied targets: status=${report.status}, full_boundary=${report.full_boundary}; no isolation pass claimed`);
});

test("redirect response counts as reachable and is never followed", async (t) => {
  let alternateRequests = 0;
  const alternate = await listenHttp((_request, response) => {
    alternateRequests += 1;
    response.end(PRIVATE_MARKER);
  });
  const alternateUrl = `http://[::1]:${alternate.address().port}/healthz`;
  const redirect = await listenHttp((_request, response) => {
    response.writeHead(302, { Location: alternateUrl });
    response.end(PRIVATE_MARKER);
  });
  try {
    const port = redirect.address().port;
    const result = await runCli(directInventory(port));
    assert.equal(result.status, 1);
    const report = readReport(result);
    assert.equal(report.status, "fail");
    assert.deepEqual(report.failures, ["direct_mcp_path_reachable"]);
    assert.ok(report.targets.every((target) =>
      target.status === "reachable" && target.http_status === 302));
    assert.equal(alternateRequests, 0);
    assert.ok(!result.stdout.includes(PRIVATE_MARKER));
    assert.ok(!result.stdout.includes(alternateUrl));
    t.diagnostic(`Redirect response: overall=${report.status}, HTTP302 reached, alternate_requests=${alternateRequests}, marker_exposed=false`);
  } finally {
    await close(redirect);
    await close(alternate);
  }
});

test("invalid direct inventory is rejected before any target request", async (t) => {
  let requests = 0;
  const server = await listenHttp((_request, response) => {
    requests += 1;
    response.end("unexpected contact");
  });
  const port = server.address().port;
  const endpoint = `http://[::1]:${port}`;
  const invalidInventories = [
    { label: "userinfo", values: { MCP_PUBLISHED_ENDPOINTS:
      `http://${USERINFO_MARKER}@[::1]:${port}` } },
    { label: "path", values: { MCP_PUBLISHED_ENDPOINTS: `${endpoint}/private` } },
    { label: "query", values: { MCP_PUBLISHED_ENDPOINTS: `${endpoint}/?token=${USERINFO_MARKER}` } },
    { label: "fragment", values: { MCP_PUBLISHED_ENDPOINTS: `${endpoint}/#${USERINFO_MARKER}` } },
    { label: "service path", values: { MCP_PROBE_HOST: "localhost/private" } },
    { label: "invalid port", values: { MCP_PROBE_PORT: "65536" } },
    { label: "too many targets", values: { MCP_IPS: Array(16).fill("::1").join(",") } },
  ];
  try {
    for (const item of invalidInventories) {
      const result = await runCli(directInventory(port, item.values));
      assert.equal(result.status, 2, item.label);
      const report = readReport(result);
      assert.equal(report.status, "unverified", item.label);
      assert.deepEqual(report.failures, ["target_inventory_invalid"], item.label);
      assert.deepEqual(report.targets, [], item.label);
      assert.ok(!result.stdout.includes(USERINFO_MARKER), item.label);
      assert.ok(!result.stdout.includes(String(port)), item.label);
    }
    assert.equal(requests, 0, "invalid inventories must not contact otherwise valid targets");
    t.diagnostic(`Invalid target cases=${invalidInventories.length}; status=unverified; contacted_targets=${requests}; secret_exposed=false`);
  } finally {
    await close(server);
  }
});
