/*
 * How long a read may take and when a failed poll asks again. Without a limit one lost answer
 * froze its page until the proxy gave up, 360 s later. Only reads take it: a POST that starts an
 * investigation answers minutes later.
 */
const READ_TIMEOUT_MS = 20_000;
const RETRY_MS = 1_000;

/**
 * The signal of one read, headers and body: the caller's abort or the timeout. A caller tells
 * them apart by its own signal, which a timeout leaves alone; error names differ per browser.
 */
export function readSignal(signal?: AbortSignal): AbortSignal {
  const timeout = AbortSignal.timeout(READ_TIMEOUT_MS);
  if (!signal) return timeout;
  // AbortSignal.any() needs Safari 17.4 or Chrome 116, newer than the rest of the console does.
  const read = new AbortController();
  for (const source of [signal, timeout]) {
    if (source.aborted) read.abort(source.reason);
    // The timeout always ends the read's signal, which takes both listeners off.
    source.addEventListener("abort", () => read.abort(source.reason), { signal: read.signal });
  }
  return read.signal;
}

/**
 * The wait after a failed poll that began at `started` (performance.now()). The time it already
 * took counts, so a timed-out poll asks again at once, one that failed at once keeps the usual
 * interval, and an API that stays down never gets more polls than a healthy one.
 */
export function retryDelay(started: number, every: number): number {
  return Math.max(RETRY_MS, every - (performance.now() - started));
}
