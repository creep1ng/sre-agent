import assert from "node:assert/strict";
import test from "node:test";
import { fetchJson } from "../scripts/demo_mcp_gateway_probe.mjs";
import { query } from "../scripts/demo_signal_cycles.mjs";

test("public gateway callers keep the HTTP request open beyond the 30-second upstream contract", async () => {
  const originalTimeout = AbortSignal.timeout;
  const originalFetch = globalThis.fetch;
  const observedTimeouts = [];
  const signals = [];
  AbortSignal.timeout = (milliseconds) => {
    observedTimeouts.push(milliseconds);
    const signal = new AbortController().signal;
    signals.push(signal);
    return signal;
  };
  globalThis.fetch = async (_url, options) => {
    assert.strictEqual(options.signal, signals.at(-1));
    return {
      status: 504,
      async json() { return { error: { code: "upstream_timeout" } }; },
    };
  };

  try {
    const probeResult = await fetchJson({
      method: "POST", url: "http://gateway.invalid/v1/mcp/tools/query_prometheus",
      token: "test-token", body: {},
    });
    const signalResult = await query(
      "http://gateway.invalid", "test-token", "/v1/mcp/tools/query_prometheus", {},
    );
    assert.equal(probeResult.status, 504);
    assert.equal(probeResult.body.error.code, "upstream_timeout");
    assert.equal(signalResult.status, 504);
    assert.equal(signalResult.body.error.code, "upstream_timeout");
    assert.equal(observedTimeouts.length, 2);
    assert.ok(observedTimeouts.every((milliseconds) => milliseconds > 30_000));
    assert.ok(observedTimeouts.every((milliseconds) => milliseconds <= 60_000));
  } finally {
    AbortSignal.timeout = originalTimeout;
    globalThis.fetch = originalFetch;
  }
});
