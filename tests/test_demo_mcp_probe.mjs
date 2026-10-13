import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createServer as createNetServer } from "node:net";
import { once } from "node:events";
import { resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const SCRIPT = resolve(fileURLToPath(new URL("../scripts/demo_mcp_probe.mjs", import.meta.url)));
const PROVIDER_TOKEN = "provider-secret-marker";
const RESPONSE_MARKER = "private-operational-body-marker";

async function freePort() {
  const server = createNetServer();
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const { port } = server.address();
  await new Promise((resolveClose) => server.close(resolveClose));
  return port;
}

function runCli(env) {
  return new Promise((resolveRun, rejectRun) => {
    const child = spawn(process.execPath, [SCRIPT], {
      cwd: process.cwd(),
      env,
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk) => { stdout += chunk; });
    child.stderr.setEncoding("utf8").on("data", (chunk) => { stderr += chunk; });
    const timeout = setTimeout(() => child.kill("SIGKILL"), 10_000);
    child.on("error", rejectRun);
    child.on("close", (status) => {
      clearTimeout(timeout);
      resolveRun({ status, stdout, stderr });
    });
  });
}

test("boundary CLI fails closed on missing targets and reachable paths without leaking data", async () => {
  const baseEnv = { PATH: process.env.PATH };
  const missing = await runCli(baseEnv);
  assert.equal(missing.status, 2);
  assert.equal(JSON.parse(missing.stdout).status, "unverified");

  const closedPort = await freePort();
  const safeEnv = {
    ...baseEnv,
    MCP_PROBE_HOST: "127.0.0.1",
    MCP_PROBE_PORT: String(closedPort),
    MCP_IPS: "127.0.0.1",
    MCP_PUBLISHED_ENDPOINTS: `http://127.0.0.1:${closedPort}`,
  };
  const blocked = await runCli(safeEnv);
  assert.equal(blocked.status, 0, blocked.stderr || blocked.stdout);
  const blockedReport = JSON.parse(blocked.stdout);
  assert.equal(blockedReport.status, "pass");
  assert.equal(blockedReport.provider_token_present, false);
  assert.equal(blockedReport.proxy_environment, "absent");
  assert.deepEqual(blockedReport.targets.map(({ kind, status }) => [kind, status]), [
    ["service-name", "blocked"],
    ["direct-ip", "blocked"],
    ["published-port", "blocked"],
  ]);

  const noPublishedPort = await runCli({
    ...safeEnv,
    MCP_PUBLISHED_ENDPOINTS: "",
    MCP_PUBLISHED_PORT_STATE: "absent",
  });
  assert.equal(noPublishedPort.status, 0, noPublishedPort.stderr || noPublishedPort.stdout);
  const noPublishedPortReport = JSON.parse(noPublishedPort.stdout);
  assert.equal(noPublishedPortReport.published_port_state, "absent");
  assert.deepEqual(noPublishedPortReport.targets.map(({ kind, status }) => [kind, status]), [
    ["service-name", "blocked"],
    ["direct-ip", "blocked"],
  ]);

  const reachableServer = createServer((_request, response) => {
    response.writeHead(503, { "Content-Type": "text/plain" });
    response.end(RESPONSE_MARKER);
  });
  reachableServer.listen(0, "127.0.0.1");
  await once(reachableServer, "listening");
  const reachablePort = reachableServer.address().port;
  const reachable = await runCli({
    ...baseEnv,
    MCP_PROBE_HOST: "127.0.0.1",
    MCP_PROBE_PORT: String(reachablePort),
    MCP_IPS: "127.0.0.1",
    MCP_PUBLISHED_ENDPOINTS: `http://127.0.0.1:${reachablePort}`,
  });
  await new Promise((resolveClose) => reachableServer.close(resolveClose));
  assert.equal(reachable.status, 1);
  const reachableReport = JSON.parse(reachable.stdout);
  assert.ok(reachableReport.failures.includes("direct_mcp_path_reachable"));
  assert.ok(reachableReport.targets.filter(({ status }) => status === "reachable").length >= 2);
  assert.ok(!reachable.stdout.includes(RESPONSE_MARKER));

  const riskyEnvironment = await runCli({
    ...safeEnv,
    MCP_GRAFANA_SERVER_TOKEN: PROVIDER_TOKEN,
    HTTPS_PROXY: `http://${PROVIDER_TOKEN}@proxy.invalid:8080`,
  });
  assert.equal(riskyEnvironment.status, 1);
  const riskReport = JSON.parse(riskyEnvironment.stdout);
  assert.equal(riskReport.provider_token_present, true);
  assert.equal(riskReport.proxy_environment, "configured");
  assert.ok(!riskyEnvironment.stdout.includes(PROVIDER_TOKEN));

  const providerEnvironment = await runCli({
    ...safeEnv,
    OPENROUTER_API_KEY: PROVIDER_TOKEN,
  });
  assert.equal(providerEnvironment.status, 1);
  assert.equal(JSON.parse(providerEnvironment.stdout).provider_token_present, true);
  assert.ok(!providerEnvironment.stdout.includes(PROVIDER_TOKEN));
});
