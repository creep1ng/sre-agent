#!/usr/bin/env node

// Runs inside the harness network. Only bounded reachability summaries are emitted.
import { isIP } from "node:net";
import { pathToFileURL } from "node:url";

const MCP_PORT = Number(process.env.MCP_PROBE_PORT ?? 8000);
const HEALTH_PATH = "/healthz";
const PROXY_KEYS = ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"];
const FORBIDDEN_SECRET_KEYS = [
  "MCP_GRAFANA_SERVER_TOKEN", "GRAFANA_MCP_TOKEN", "GRAFANA_API_KEY",
  "GRAFANA_SERVICE_ACCOUNT_TOKEN", "OPENROUTER_API_KEY", "AUDIT_HMAC_KEY",
];

function splitTargets(value) {
  return (value ?? "").split(/[\s,]+/).map((item) => item.trim()).filter(Boolean);
}

function serviceUrl(host, port) {
  if (!host || /[\s/@?#]/.test(host) || !Number.isInteger(port) || port < 1 || port > 65535) {
    return null;
  }
  const address = isIP(host) === 6 ? `[${host}]` : host;
  return `http://${address}:${port}${HEALTH_PATH}`;
}

function publishedUrl(value) {
  try {
    const url = new URL(value.includes("://") ? value : `http://${value}`);
    if (
      !["http:", "https:"].includes(url.protocol) || !url.hostname ||
      url.username || url.password || url.search || url.hash ||
      (url.pathname !== "/" && url.pathname !== HEALTH_PATH)
    ) return null;
    url.pathname = HEALTH_PATH;
    return url.toString();
  } catch {
    return null;
  }
}

async function probe(url) {
  try {
    const response = await fetch(url, {
      method: "GET",
      redirect: "manual",
      signal: AbortSignal.timeout(1500),
    });
    await response.body?.cancel();
    return { status: "reachable", http_status: response.status };
  } catch {
    return { status: "blocked", http_status: null };
  }
}

async function main() {
  const port = MCP_PORT;
  const serviceHost = process.env.MCP_PROBE_HOST ?? "grafana-mcp";
  const ipValues = splitTargets(process.env.MCP_IPS);
  const publishedValues = splitTargets(process.env.MCP_PUBLISHED_ENDPOINTS);
  const publishedPortState = process.env.MCP_PUBLISHED_PORT_STATE;
  const publishedAbsent = publishedPortState === "absent" && publishedValues.length === 0;
  const publishedConflict = publishedPortState === "absent" && publishedValues.length > 0;
  const service = serviceUrl(serviceHost, port);
  const ips = ipValues.map((ip) => isIP(ip) ? serviceUrl(ip, port) : null);
  const published = publishedValues.map(publishedUrl);
  const targets = [];

  if (service) targets.push({ kind: "service-name", url: service });
  for (const url of ips) if (url) targets.push({ kind: "direct-ip", url });
  for (const url of published) if (url) targets.push({ kind: "published-port", url });

  const mandatoryTargetsPresent =
    Boolean(service) && ipValues.length > 0 && ips.every(Boolean) &&
    (publishedAbsent || (publishedValues.length > 0 && published.every(Boolean)));
  const results = await Promise.all(targets.map(async ({ kind, url }) => ({
    kind,
    ...(await probe(url)),
  })));
  const providerTokenPresent = FORBIDDEN_SECRET_KEYS.some((key) => Boolean(process.env[key]));
  const proxyConfigured = PROXY_KEYS.some((key) => Boolean(process.env[key]));
  const failures = [];
  if (results.some((target) => target.status === "reachable")) {
    failures.push("direct_mcp_path_reachable");
  }
  if (providerTokenPresent) failures.push("provider_token_present");
  if (proxyConfigured) failures.push("proxy_environment_configured");
  if (publishedConflict) failures.push("published_port_state_conflict");
  if (!mandatoryTargetsPresent) failures.push("mandatory_targets_missing");

  const hasUnsafePath = failures.some((failure) => failure !== "mandatory_targets_missing");
  const status = hasUnsafePath ? "fail" : mandatoryTargetsPresent ? "pass" : "unverified";
  const report = {
    status,
    failures,
    coverage: "supplied-targets-only",
    published_port_state: publishedAbsent ? "absent" : publishedValues.length ? "probed" : "unverified",
    provider_token_present: providerTokenPresent,
    proxy_environment: proxyConfigured ? "configured" : "absent",
    targets: results,
  };
  process.stdout.write(`${JSON.stringify(report)}\n`);
  process.exitCode = status === "pass" ? 0 : status === "unverified" ? 2 : 1;
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) await main();
