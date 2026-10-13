#!/usr/bin/env node

// Sanitized, public-gateway-only evidence probe for issue #45 (MCP45-1).
// The upstream witness is supplied separately as sanitized evidence; this
// script never connects to Grafana MCP, a database, or an audit store.

import { readFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";

const EXPECTED_SERVER = "grafana-mcp";
const EXPECTED_TOOLS = ["query_elasticsearch", "query_prometheus"];
const REPORT_SCHEMA = "sre-agent.mcp45-1-probe/v1";
const GATEWAY_RESPONSE_TIMEOUT_MS = 35_000;
const METRIC_QUERY = {
  datasource_uid: "webstore-metrics",
  expr: "count(traces_span_metrics_calls_total)",
  query_type: "instant",
  end_time: "now",
};
const LOG_QUERY = {
  datasource_uid: "webstore-logs",
  index: "otel-logs-*",
  query: "resource.service.name:checkout",
  start_time: "now-5m",
  end_time: "now",
  limit: 1,
};

function validGatewayUrl(value) {
  try {
    const url = new URL(value);
    return (url.protocol === "http:" || url.protocol === "https:") &&
      !url.username && !url.password && !url.search && !url.hash
      ? url.origin
      : null;
  } catch {
    return null;
  }
}

export async function fetchJson({ method, url, token, body }) {
  const headers = { Accept: "application/json", Authorization: `Bearer ${token}` };
  const options = { method, headers, signal: AbortSignal.timeout(GATEWAY_RESPONSE_TIMEOUT_MS) };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  let payload = {};
  try {
    payload = await response.json();
  } catch {
    // A non-JSON response is represented only by its HTTP status.
  }
  return { status: response.status, body: payload };
}

function safeRequestId(value) {
  return typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value)
    ? value
    : null;
}

function summarizeDiscovery(status, body) {
  const listed = Array.isArray(body?.tools)
    ? body.tools.map((tool) => tool?.tool_id).filter((id) => typeof id === "string")
    : [];
  const tools = [...new Set(listed.filter((id) => EXPECTED_TOOLS.includes(id)))].sort();
  const exact =
    status === 200 && body?.server?.server_id === EXPECTED_SERVER &&
    listed.length === EXPECTED_TOOLS.length &&
    tools.length === EXPECTED_TOOLS.length &&
    listed.every((id) => EXPECTED_TOOLS.includes(id));
  return { ok: exact, server: body?.server?.server_id === EXPECTED_SERVER ? EXPECTED_SERVER : null, tools };
}

function normalizedErrorKind(status, body) {
  if (status === 504 && body?.error?.code === "upstream_timeout") return "upstream_timeout";
  if (status === 503 && body?.error?.code === "upstream_unavailable") return "upstream_unavailable";
  return null;
}

function summarizeMetric(status, body) {
  const result = Array.isArray(body?.result) ? body.result : [];
  const warnings = Array.isArray(body?.warnings) ? body.warnings : [];
  const resultType = body?.result_type === "vector" ? "vector" : null;
  return {
    ok: status === 200 && resultType === "vector" && result.length > 0,
    failure: status === 200 ? "metric_signal_missing" : "metric_query_failed",
    source: METRIC_QUERY.datasource_uid,
    window: "instant@now",
    http_status: status,
    error_kind: normalizedErrorKind(status, body),
    result_type: resultType,
    result_count: result.length,
    warning_count: warnings.length,
  };
}

function summarizeLogs(status, body) {
  const documents = Array.isArray(body?.documents) ? body.documents : [];
  const warnings = Array.isArray(body?.warnings) ? body.warnings : [];
  const total = Number.isSafeInteger(body?.total) && body.total >= 0 ? body.total : null;
  return {
    ok: status === 200 && total !== null && total > 0 && documents.length > 0,
    failure: status === 200 ? "log_signal_missing" : "log_query_failed",
    source: LOG_QUERY.datasource_uid,
    window: `${LOG_QUERY.start_time}..${LOG_QUERY.end_time}`,
    http_status: status,
    error_kind: normalizedErrorKind(status, body),
    result_count: total,
    returned_count: documents.length,
    warning_count: warnings.length,
  };
}

function failureResult(code) {
  return {
    schema: REPORT_SCHEMA,
    phase: "gateway-probe",
    status: "fail",
    failures: [code],
    discovery: { server: null, tools: [] },
    metric: null,
    logs: null,
    denied: { http_status: null, error_code: null, request_id: null, upstream_delta: null },
    witness: null,
  };
}

function sanitizedReport(report) {
  if (
    !report || report.schema !== REPORT_SCHEMA || report.phase !== "gateway-probe" ||
    report.status !== "pending" || !Array.isArray(report.failures) ||
    !report.failures.includes("upstream_witness_pending") ||
    report.discovery?.server !== EXPECTED_SERVER ||
    JSON.stringify(report.discovery?.tools) !== JSON.stringify(EXPECTED_TOOLS) ||
    report.metric?.http_status !== 200 || report.metric?.source !== METRIC_QUERY.datasource_uid ||
    report.metric?.window !== "instant@now" || report.metric?.result_type !== "vector" ||
    !Number.isSafeInteger(report.metric?.result_count) || report.metric.result_count < 1 ||
    report.logs?.http_status !== 200 || report.logs?.source !== LOG_QUERY.datasource_uid ||
    report.logs?.window !== `${LOG_QUERY.start_time}..${LOG_QUERY.end_time}` ||
    !Number.isSafeInteger(report.logs?.result_count) || report.logs.result_count < 1 ||
    !Number.isSafeInteger(report.logs?.returned_count) || report.logs.returned_count < 1 ||
    report.denied?.http_status !== 403 || report.denied?.error_code !== "resource_unavailable" ||
    !safeRequestId(report.denied?.request_id) || report.denied?.upstream_delta !== null
  ) {
    return null;
  }

  return {
    schema: REPORT_SCHEMA,
    phase: "gateway-probe",
    status: "pending",
    failures: ["upstream_witness_pending"],
    discovery: { server: EXPECTED_SERVER, tools: EXPECTED_TOOLS },
    metric: {
      source: METRIC_QUERY.datasource_uid,
      window: "instant@now",
      http_status: 200,
      result_type: "vector",
      result_count: report.metric.result_count,
      warning_count: Number.isSafeInteger(report.metric.warning_count) ? report.metric.warning_count : 0,
    },
    logs: {
      source: LOG_QUERY.datasource_uid,
      window: `${LOG_QUERY.start_time}..${LOG_QUERY.end_time}`,
      http_status: 200,
      result_count: report.logs.result_count,
      returned_count: report.logs.returned_count,
      warning_count: Number.isSafeInteger(report.logs.warning_count) ? report.logs.warning_count : 0,
    },
    denied: {
      http_status: 403,
      error_code: "resource_unavailable",
      request_id: report.denied.request_id,
      upstream_delta: null,
    },
    witness: null,
  };
}

function reconcileWitness(witness, deniedRequestId) {
  if (!witness || typeof witness !== "object" || Array.isArray(witness)) {
    return { failure: "upstream_witness_unavailable" };
  }
  const { kind, source, request_id: requestId, before, after } = witness;
  if (
    !["upstream-counter", "audit-counter"].includes(kind) ||
    typeof source !== "string" || !/^[A-Za-z0-9_.:-]{1,128}$/.test(source) ||
    !safeRequestId(requestId) || !Number.isSafeInteger(before) || before < 0 ||
    !Number.isSafeInteger(after) || after < 0 || after < before
  ) {
    return { failure: "upstream_witness_unavailable" };
  }
  if (requestId !== deniedRequestId) return { failure: "upstream_witness_mismatch" };
  return { kind, source, request_id: requestId, delta: after - before };
}

/**
 * Combine a saved pending report and separate sanitized witness without network access.
 * Witness JSON contains only `kind`, `source`, `request_id`, `before`, and `after`;
 * its request_id must equal the ID in the saved denial report.
 */
export function reconcileReport(report, witness) {
  const normalized = sanitizedReport(report);
  if (!normalized) return failureResult("probe_report_invalid");

  const safeWitness = reconcileWitness(witness, normalized.denied.request_id);
  if (safeWitness.failure) {
    return { ...normalized, status: "fail", failures: [safeWitness.failure] };
  }

  normalized.denied.upstream_delta = safeWitness.delta;
  normalized.witness = {
    kind: safeWitness.kind,
    source: safeWitness.source,
    request_id: safeWitness.request_id,
  };
  if (safeWitness.delta !== 0) {
    return { ...normalized, status: "fail", failures: ["denied_upstream_delta_nonzero"] };
  }
  return { ...normalized, status: "pass", failures: [] };
}

/**
 * Run the public API evidence probe. The upstream counter/audit witness is
 * reconciled offline after this probe; a successful probe therefore stays pending.
 */
export async function runProbe({
  gatewayUrl,
  humanToken,
  restrictedToken,
  request = fetchJson,
}) {
  const origin = validGatewayUrl(gatewayUrl);
  if (!origin || !humanToken || !restrictedToken) return failureResult("probe_configuration_missing");

  const call = async (method, path, token, body) => {
    try {
      return await request({ method, url: `${origin}${path}`, token, body });
    } catch {
      return { status: 0, body: {} };
    }
  };
  const failures = [];
  const discoveryResponse = await call("GET", "/v1/mcp/discovery", humanToken);
  const discovery = summarizeDiscovery(discoveryResponse.status, discoveryResponse.body);
  if (!discovery.ok) failures.push("filtered_discovery_mismatch");

  const metricResponse = await call(
    "POST", "/v1/mcp/tools/query_prometheus", humanToken, METRIC_QUERY,
  );
  const metric = summarizeMetric(metricResponse.status, metricResponse.body);
  if (!metric.ok) failures.push(metric.failure);

  const logResponse = await call(
    "POST", "/v1/mcp/tools/query_elasticsearch", humanToken, LOG_QUERY,
  );
  const logs = summarizeLogs(logResponse.status, logResponse.body);
  if (!logs.ok) failures.push(logs.failure);

  const deniedResponse = await call(
    "POST", "/v1/mcp/tools/query_prometheus", restrictedToken, METRIC_QUERY,
  );
  const deniedBody = deniedResponse.body ?? {};
  const deniedRequestId = safeRequestId(deniedBody.request_id);
  const denied = {
    http_status: deniedResponse.status,
    error_code: deniedBody.error?.code === "resource_unavailable" ? "resource_unavailable" : null,
    request_id: deniedRequestId,
    upstream_delta: null,
  };
  if (denied.http_status !== 403 || denied.error_code !== "resource_unavailable" || !deniedRequestId) {
    failures.push("known_id_invocation_not_denied");
  }

  const coreFailures = [...new Set(failures)];
  const status = coreFailures.length ? "fail" : "pending";
  if (status === "pending") failures.push("upstream_witness_pending");

  return {
    schema: REPORT_SCHEMA,
    phase: "gateway-probe",
    status,
    failures: [...new Set(failures)],
    discovery: { server: discovery.server, tools: discovery.tools },
    metric: {
      source: metric.source,
      window: metric.window,
      http_status: metric.http_status,
      error_kind: metric.error_kind,
      result_type: metric.result_type,
      result_count: metric.result_count,
      warning_count: metric.warning_count,
    },
    logs: {
      source: logs.source,
      window: logs.window,
      http_status: logs.http_status,
      error_kind: logs.error_kind,
      result_count: logs.result_count,
      returned_count: logs.returned_count,
      warning_count: logs.warning_count,
    },
    denied,
    witness: null,
  };
}

async function loadJsonFile(path) {
  if (!path) return null;
  try {
    const file = await readFile(path);
    if (file.byteLength > 16_384) return null;
    return JSON.parse(file.toString("utf8"));
  } catch {
    return null;
  }
}

async function main() {
  const [mode, reportPath, witnessFlag, witnessPath] = process.argv.slice(2);
  const result = mode === "--reconcile"
    ? witnessFlag === "--witness"
      ? reconcileReport(await loadJsonFile(reportPath), await loadJsonFile(witnessPath))
      : failureResult("reconciliation_arguments_invalid")
    : await runProbe({
        gatewayUrl: process.env.MCP_GATEWAY_URL ?? "http://api:8000",
        humanToken: process.env.DEMO_HUMAN_API_KEY,
        restrictedToken: process.env.RESTRICTED_HARNESS_API_KEY,
      });
  process.stdout.write(`${JSON.stringify(result)}\n`);
  process.exitCode = result.status === "pass" ? 0 : result.status === "pending" ? 2 : 1;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main();
