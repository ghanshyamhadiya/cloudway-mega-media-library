import { describe, expect, it } from "vitest";
import {
  byteAt,
  cachedFractions,
  type Extent,
  formatWait,
  minimumWait,
  planStart,
  REQUEST_LATENCY_SECONDS,
  START_THRESHOLD_SECONDS,
  THROUGHPUT_HEADROOM,
} from "@/lib/buffer-plan";

/** Deterministic PRNG so failures reproduce. */
function rng(seed: number) {
  let state = seed >>> 0 || 1;
  return () => {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return (state >>> 0) / 4294967296;
  };
}

function randomExtents(random: () => number, size: number): Extent[] {
  const cuts = Array.from({ length: Math.floor(random() * 8) * 2 }, () => Math.floor(random() * size)).sort((a, b) => a - b);
  const extents: Extent[] = [];
  for (let index = 0; index + 1 < cuts.length; index += 2) {
    const start = cuts[index]!;
    const end = cuts[index + 1]!;
    const previous = extents.at(-1);
    // Keep them disjoint and non-touching, as the server's are normalised.
    if (end > start && (!previous || start > previous[1])) extents.push([start, end]);
  }
  return extents;
}

function merge(extents: Extent[]): Extent[] {
  const merged: Extent[] = [];
  for (const [start, end] of [...extents].sort((a, b) => a[0] - b[0])) {
    const last = merged.at(-1);
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  return merged;
}

/**
 * The model evaluated at every byte boundary, with no cleverness: data up to
 * point x must have arrived by the time playback reaches x.
 */
function bruteForceWait(size: number, r: number, p: number, t: number, latency: number, extents: Extent[]) {
  const cached = (byte: number) => extents.some(([start, end]) => start <= byte && byte < end);
  let worst = 0;
  let uncached = 0;
  let gaps = 0;
  for (let x = p; x <= size; x += 1) {
    const arrival = gaps * latency + uncached / t;
    worst = Math.max(worst, arrival - (x - p) / r);
    if (x < size && !cached(x)) {
      if (x === p || cached(x - 1)) gaps += 1;
      uncached += 1;
    }
  }
  return worst;
}

describe("minimumWait", () => {
  it("matches a byte-by-byte evaluation across random cache layouts", () => {
    for (let seed = 1; seed <= 500; seed += 1) {
      const random = rng(seed);
      const size = 200 + Math.floor(random() * 1800);
      const r = 5 + random() * 200;
      const t = 5 + random() * 200;
      const latency = random() < 0.3 ? 0 : random() * 8;
      const p = Math.floor(random() * size);
      const extents = randomExtents(random, size);

      const exact = minimumWait(size, r, p, t, latency, extents);
      const brute = bruteForceWait(size, r, p, t, latency, extents);

      // The boundary walk is the supremum over continuous positions; a byte
      // grid can undershoot it by at most one byte's worth of time on each side.
      const grid = 1 / t + 1 / r;
      expect(brute, `seed ${seed}`).toBeLessThanOrEqual(exact + 1e-9);
      expect(brute, `seed ${seed}`).toBeGreaterThanOrEqual(exact - grid - 1e-9);
    }
  });

  it("reproduces the baseline arithmetic for a 3 GB film at 0.5 MB/s", () => {
    // docs/playback-performance.md: 32:48 of 2160p demands ~1.53 MB/s against
    // ~0.5 MB/s of supply, so about 68 minutes of waiting from a cold cache.
    const size = 3e9;
    const duration = 32 * 60 + 48;
    const wait = minimumWait(size, size / duration, 0, 0.5e6, 0, []);
    expect(wait).toBeCloseTo(size / 0.5e6 - duration, 6);
    expect(wait / 60).toBeGreaterThan(66);
    expect(wait / 60).toBeLessThan(69);
  });

  it("costs only the first request latency when the link outpaces playback", () => {
    expect(minimumWait(1000, 10, 0, 100, 6, [])).toBeCloseTo(6, 9);
  });

  it("needs no wait at all for a fully cached file", () => {
    expect(minimumWait(1000, 10, 0, 1, 6, [[0, 1000]])).toBe(0);
    expect(minimumWait(1000, 10, 400, 1, 6, [[0, 1000]])).toBe(0);
  });

  it("uses a cached run ahead of the playhead as a head start", () => {
    // 10 s of cached playback covers the 6 s latency of the gap after it.
    expect(minimumWait(1000, 10, 0, 100, 6, [[0, 100]])).toBe(0);
    // 2 s of cached playback does not: 4 s are still owed.
    expect(minimumWait(1000, 10, 0, 100, 6, [[0, 20]])).toBeCloseTo(4, 9);
  });

  it("ignores cached bytes behind the start position", () => {
    const behind = minimumWait(1000, 10, 500, 5, 0, [[0, 400]]);
    const none = minimumWait(1000, 10, 500, 5, 0, []);
    expect(behind).toBeCloseTo(none, 9);
  });

  it("never waits longer with more cached or a faster link", () => {
    for (let seed = 1; seed <= 200; seed += 1) {
      const random = rng(seed * 7919);
      const size = 1000;
      const p = Math.floor(random() * size);
      const extents = randomExtents(random, size);
      const base = minimumWait(size, 20, p, 10, 3, extents);
      expect(minimumWait(size, 20, p, 20, 3, extents)).toBeLessThanOrEqual(base + 1e-9);
      expect(minimumWait(size, 20, p, 10, 3, merge([...extents, [p, Math.min(size, p + 50)]]))).toBeLessThanOrEqual(base + 1e-9);
    }
  });
});

describe("planStart", () => {
  const film = { sizeBytes: 3e9, durationSeconds: 1968, startSeconds: 0, extents: [] as Extent[] };

  it("declines to plan without a throughput figure or a duration", () => {
    expect(planStart({ ...film, bytesPerSecond: null })).toEqual({ kind: "unknown" });
    expect(planStart({ ...film, bytesPerSecond: 0 })).toEqual({ kind: "unknown" });
    expect(planStart({ ...film, durationSeconds: 0, bytesPerSecond: 1e6 })).toEqual({ kind: "unknown" });
  });

  it("does not wait for a speed sample when the remaining media is on disk", () => {
    expect(planStart({ ...film, startSeconds: 984, bytesPerSecond: null, extents: [[1.5e9, 3e9]] })).toEqual({ kind: "ready" });
  });

  it("reserves more headroom at double speed without moving the resume byte", () => {
    const base = { ...film, startSeconds: 984, bytesPerSecond: 2e6 };
    expect(planStart(base).kind).toBe("ready");
    const fast = planStart({ ...base, playbackRate: 2 });
    expect(fast.kind).toBe("wait");
    expect(fast.kind === "wait" && fast.waitSeconds).toBeCloseTo(6 + 1.5e9 / 1.7e6 - 492);
  });

  it("starts straight away when the link comfortably outpaces playback", () => {
    // Only the unavoidable first-byte latency remains, which is ordinary loading.
    expect(planStart({ ...film, bytesPerSecond: 10e6 })).toEqual({ kind: "ready" });
  });

  it("asks for a wait on a slow link, planned against headroom", () => {
    const plan = planStart({ ...film, bytesPerSecond: 0.5e6 });
    expect(plan.kind).toBe("wait");
    if (plan.kind !== "wait") return;
    const effective = 0.5e6 * THROUGHPUT_HEADROOM;
    expect(plan.waitSeconds).toBeCloseTo(REQUEST_LATENCY_SECONDS + film.sizeBytes / effective - film.durationSeconds, 3);
    expect(plan.bytesPerSecond).toBe(0.5e6);
  });

  it("plans from the resume position, not the start of the file", () => {
    const fromStart = planStart({ ...film, bytesPerSecond: 0.5e6 });
    const nearEnd = planStart({ ...film, startSeconds: 1900, bytesPerSecond: 0.5e6 });
    expect(fromStart.kind).toBe("wait");
    // 68 s of film left needs ~104 MB, well within a short wait.
    expect(nearEnd.kind === "wait" ? nearEnd.waitSeconds : 0).toBeLessThan(
      fromStart.kind === "wait" ? fromStart.waitSeconds / 10 : Infinity,
    );
  });

  it("does not ask once the cache has pulled far enough ahead", () => {
    // Cached through 40 % of the film at a rate that needs a head start: the
    // cached run provides it, so the viewer is not asked to wait again.
    const plan = planStart({ ...film, bytesPerSecond: 1.2e6, extents: [[0, 1.8e9]] });
    expect(plan).toEqual({ kind: "ready" });
  });

  it("puts the start threshold on top of the unavoidable latency only for uncached starts", () => {
    // 10 B/s of playback on a 100 B/s effective link: only latency matters.
    const base = { sizeBytes: 1000, durationSeconds: 100, startSeconds: 0, bytesPerSecond: 100 / THROUGHPUT_HEADROOM };

    // Uncached start: the 6 s first-byte delay is ordinary loading, so no question.
    expect(planStart({ ...base, extents: [] })).toEqual({ kind: "ready" });

    // Cached start with only 1 s of cached playback before a gap: the 6 s
    // latency then lands mid-playback, a real 5 s stall, so it is asked about.
    const cachedStart = planStart({ ...base, extents: [[0, 10]] });
    expect(5).toBeGreaterThan(START_THRESHOLD_SECONDS);
    expect(cachedStart.kind).toBe("wait");
    expect(cachedStart.kind === "wait" && cachedStart.waitSeconds).toBeCloseTo(5, 9);
  });
});

describe("helpers", () => {
  it("maps playback time to a byte offset, clamped to the file", () => {
    expect(byteAt(50, 1000, 100)).toBe(500);
    expect(byteAt(-5, 1000, 100)).toBe(0);
    expect(byteAt(500, 1000, 100)).toBe(1000);
    expect(byteAt(10, 1000, 0)).toBe(0);
  });

  it("turns extents into scrub-bar fractions", () => {
    expect(cachedFractions([[0, 250], [500, 1200]], 1000)).toEqual([[0, 0.25], [0.5, 1]]);
    expect(cachedFractions([[0, 10]], 0)).toEqual([]);
  });

  it("phrases waits at a precision the estimate can honestly support", () => {
    expect(formatWait(3)).toBe("about 5 s");
    expect(formatWait(42)).toBe("about 45 s");
    expect(formatWait(61)).toBe("about 2 min");
    expect(formatWait(4032)).toBe("about 1 h 8 min");
    expect(formatWait(7199)).toBe("about 2 h");
  });
});
