/*
 * How long a read may take and when a failed poll asks again. Without a limit one lost answer
 * froze its page until the proxy gave up, 360 s later. Only reads take it: a POST that starts an
 * investigation answers minutes later.
 */
const READ_TIMEOUT_MS = 20_000;
const RETRY_MS = 1_000;
/** A browser opens 6 connections to a host over HTTP/1.1; the alerts and a decision need one too. */
const PARALLEL_READS = 4;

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
 * Reads every item, a few at a time, each with the signal it is given. The first failure is the one
 * thrown and aborts the other reads, so none of them ends during the poll that follows.
 */
export async function readAll<T>(items: T[], signal: AbortSignal, read: (item: T, signal: AbortSignal) => Promise<void>): Promise<void> {
  const batch = new AbortController();
  const stop = () => batch.abort(signal.reason);
  if (signal.aborted) stop();
  signal.addEventListener("abort", stop, { signal: batch.signal });
  const queue = items.values(); // Shared: each lane takes the next item.
  const lane = async () => {
    for (const item of queue) await read(item, batch.signal);
  };
  try {
    await Promise.all(Array.from({ length: PARALLEL_READS }, lane));
  } finally {
    batch.abort();
  }
}

/**
 * The wait after a failed poll that began at `started` (performance.now()). The time it already
 * took counts, so a timed-out poll asks again at once, one that failed at once keeps the usual
 * interval, and an API that stays down never gets more polls than a healthy one.
 */
export function retryDelay(started: number, every: number): number {
  return Math.max(RETRY_MS, every - (performance.now() - started));
}
