/**
 * How long to wait before starting so playback never overtakes the download.
 *
 * The model: playback consumes the file at its average rate r = size / duration
 * bytes per second. The server's filler downloads sequentially from the start
 * position, skipping ranges already cached, and each uncached gap costs one
 * provider request latency before its first byte. Byte x is needed at
 * W + (x − p) / r and arrives at L · gaps(x) + uncached(p, x) / T, where W is
 * the wait, p the start byte, T the planning throughput and L the latency.
 *
 * Zero stalls needs arrival ≤ need for every x, so the minimum wait is the
 * maximum of (arrival − playback time) over the file. Both sides are piecewise
 * linear in x, so that maximum lies at a gap boundary; evaluating every gap's
 * start and end gives the exact answer without scanning bytes.
 *
 * Average bitrate is an approximation: variable-bitrate video spends bytes
 * unevenly, which the throughput headroom partly absorbs. The player's stall
 * watchdog remains the safety net.
 */

export type Extent = [number, number];

/** MEGA's rate swung from 1.95 to 3.09 MiB/s across three back-to-back runs in
 *  Phase 2, so plans assume a link slower than the latest measurement. */
export const THROUGHPUT_HEADROOM = 0.85;
/** Conservative allowance for a fresh request on an unmeasured connection. */
export const REQUEST_LATENCY_SECONDS = 6;
/** A wait this much longer than the unavoidable first-byte delay is not worth
 *  a question; the player just starts. */
export const START_THRESHOLD_SECONDS = 3;

export type BufferInput = {
  sizeBytes: number;
  durationSeconds: number;
  startSeconds: number;
  playbackRate?: number;
  /** Measured provider throughput, before headroom. */
  bytesPerSecond: number | null;
  extents: Extent[];
};

export type StartPlan =
  | { kind: "unknown" }
  | { kind: "ready" }
  | { kind: "wait"; waitSeconds: number; bytesPerSecond: number };

/** Byte offset of a playback time, under the average-bitrate assumption. */
export function byteAt(seconds: number, sizeBytes: number, durationSeconds: number): number {
  if (durationSeconds <= 0) return 0;
  const offset = Math.floor((seconds / durationSeconds) * sizeBytes);
  return Math.min(Math.max(offset, 0), sizeBytes);
}

/**
 * Minimum wait, in seconds, for stall-free playback from ``startByte`` given an
 * effective download rate and per-gap latency. Exported separately from the
 * planning constants so tests can check the arithmetic against brute force.
 */
export function minimumWait(
  sizeBytes: number,
  mediaBytesPerSecond: number,
  startByte: number,
  downloadBytesPerSecond: number,
  latencySeconds: number,
  extents: Extent[],
): number {
  let worst = 0;
  let uncached = 0;
  let gaps = 0;
  let cursor = startByte;
  const evaluate = (x: number) => {
    const arrival = gaps * latencySeconds + uncached / downloadBytesPerSecond;
    const needed = (x - startByte) / mediaBytesPerSecond;
    worst = Math.max(worst, arrival - needed);
  };
  const gap = (end: number) => {
    gaps += 1;
    evaluate(cursor);
    uncached += end - cursor;
    evaluate(end);
    cursor = end;
  };
  for (const [start, end] of [...extents].sort((a, b) => a[0] - b[0])) {
    if (end <= cursor) continue;
    if (start >= sizeBytes) break;
    if (start > cursor) gap(start);
    cursor = Math.max(cursor, end);
    if (cursor >= sizeBytes) return worst;
  }
  if (cursor < sizeBytes) gap(sizeBytes);
  return worst;
}

export function isCached(extents: Extent[], offset: number): boolean {
  return extents.some(([start, end]) => start <= offset && offset < end);
}

export function planStart(input: BufferInput): StartPlan {
  const { sizeBytes, durationSeconds, startSeconds, bytesPerSecond, extents } = input;
  const rate = input.playbackRate ?? 1;
  if (durationSeconds <= 0 || sizeBytes <= 0 || !Number.isFinite(rate) || rate <= 0) {
    return { kind: "unknown" };
  }
  const startByte = byteAt(startSeconds, sizeBytes, durationSeconds);
  if (startByte >= sizeBytes || extents.some(([a, b]) => a <= startByte && b >= sizeBytes)) {
    return { kind: "ready" };
  }
  if (!bytesPerSecond || bytesPerSecond <= 0) return { kind: "unknown" };
  const waitSeconds = minimumWait(
    sizeBytes,
    (sizeBytes / durationSeconds) * rate,
    startByte,
    bytesPerSecond * THROUGHPUT_HEADROOM,
    REQUEST_LATENCY_SECONDS,
    extents,
  );
  // Starting on an uncached byte always costs one request latency, whatever
  // the link speed. That is ordinary loading, not a reason to ask the viewer.
  const unavoidable = isCached(extents, startByte) ? 0 : REQUEST_LATENCY_SECONDS;
  return waitSeconds <= unavoidable + START_THRESHOLD_SECONDS
    ? { kind: "ready" }
    : { kind: "wait", waitSeconds, bytesPerSecond };
}

/** Cached extents as [start, end) fractions of the file, for the scrub bar. */
export function cachedFractions(extents: Extent[], sizeBytes: number): Extent[] {
  if (sizeBytes <= 0) return [];
  return extents
    .map(([start, end]): Extent => [Math.max(0, start) / sizeBytes, Math.min(end, sizeBytes) / sizeBytes])
    .filter(([start, end]) => end > start);
}

export function formatWait(seconds: number): string {
  if (seconds < 60) return `about ${Math.max(1, Math.ceil(seconds / 5) * 5)} s`;
  if (seconds < 3600) return `about ${Math.ceil(seconds / 60)} min`;
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.ceil((seconds % 3600) / 60);
  return minutes === 60 ? `about ${hours + 1} h` : `about ${hours} h ${minutes} min`;
}
