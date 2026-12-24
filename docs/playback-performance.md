# Playback performance

Measured numbers, not impressions. Re-run these after any change to the streaming
path and update the table, so a regression shows up as a number.

## Baseline — 2026-09-17, before Phase 0

Taken on the development machine against a real MEGA account.

| Measurement | Result |
|---|---|
| ISP downlink (Cloudflare, 25 MB) | **8.4 MB/s** (67 Mbit/s) |
| MEGA through the bridge, 8 MiB ranged read | **0.54 MB/s** |
| MEGA through native `mega-cat`, 20 s sample | **0.499 MB/s** |
| 8 × 1 MiB parallel vs one 8 MiB sequential | 16.2 s vs 15.7 s |
| `/probe` (ffprobe over WebDAV), 3 GB MP4 | **74.0 s** |
| `/content` TTFB | 50–200 ms |
| MEGAcmd configured speed limit | none |

### What the baseline establishes

**The ceiling is MEGA's, not ours.** WebDAV and MEGAcmd's own transfer path deliver
the same ~0.5 MB/s while the line does 8.4 MB/s, so the transport is not the
constraint. Parallel connections do not raise the aggregate, so request
concurrency is not the constraint either. These are free accounts and one is over
quota, which is when MEGA throttles.

**Live 2160p cannot work at this rate.** A 3 GB file over 32:48 demands ~1.53 MB/s
against ~0.5 MB/s of supply. Playing it start to finish without a stall requires
pre-buffering `(bitrate − throughput) × duration ≈ 2.03 GB`, about 68 minutes.
That is arithmetic; no backend change alters it. Phases 2 and 3 exist to make the
wait honest and to make sure it is never paid twice.

## Phase 1 — fast start

| Measurement | Before | After |
|---|---|---|
| `GET /playback`, uncached file | 74.0 s | **3.74 s** |
| `GET /playback`, after background probe lands | 74.0 s | **17 ms** |

The descriptor no longer blocks on ffprobe. A 64 KiB header read confirms the
container, playback starts on a provisional descriptor, and the real probe runs in
the background and is picked up by the player's poll.

## Phase 2 — local disk cache (2026-09-23)

Measured by driving the real filler and cache against the real bridge, using the
production session path (`session_factory_for`), on a 456 MiB MP4. A different
account from the baseline, so absolute MEGA rates are not comparable across the
two tables; the comparisons that matter are within this one.

| Measurement | Result |
|---|---|
| Cold start: first 64 KiB cached | 5.44 s |
| Then to 2 MiB contiguous | +1.61 s |
| Seek to 60 %: first 64 KiB at new offset | 6.31 s |
| Direct 8 MiB read, same account: time to first byte | 5.1–7.1 s |
| Sustained fill, 30 s | 1.43 MiB/s |
| **Serving cached bytes from disk** | **82 MiB/s** |
| Cached bytes vs a direct MEGA read of the same 1 MiB | **byte-identical** (SHA-256) |

Fetch window A/B/A, 75 s each, same file, back to back:

| Window | Rate |
|---|---|
| 32 MiB | 1.95 MiB/s |
| 128 MiB | 2.66 MiB/s |
| 32 MiB | 3.09 MiB/s |

### What Phase 2 establishes

**Anything cached plays ~57× faster than MEGA delivers it** (82 vs 1.43 MiB/s), so
replays, backward seeks and anything the filler got ahead of never wait on the
provider. Playback reads from local disk no matter how slow MEGA is.

**The first-byte cost is per provider request, and it's ~5–7 s.** Direct reads
pay it every time, so the old proxy paid it on *every* browser range request. The
filler pays it once per 32 MiB window. It still sets the floor for cold starts and
for seeks outside the cached region. Phase 4 (reusing the WebDAV URL) goes after
exactly this.

**The window size is within MEGA's noise.** The same 32 MiB setting produced both
the slowest and the fastest run, so the 128 MiB result is not evidence of an
improvement, and the setting is unchanged. MEGA's rate also drifted upward across
the three runs, from 1.95 to 3.09 MiB/s.

## Phase 3 — ETA acceptance run (2026-09-23): failed, and why

The plan's check: estimate throughput one minute into a fill, predict how long
the next 600 s worth of bytes should take, and time it for real. Target: ±20 %.
Run on a 2.4 GB MP4.

| | |
|---|---|
| Estimate at t = 60 s | 3.15 MiB/s → 1,889 MiB predicted in 600 s |
| Reality | 1,249 MiB in 1,504 s, then the account stopped sending data |
| Error | **+151 %**, under-estimated |

Cache growth per two-minute interval, against what the estimator reported:

| Interval | Actual growth | Estimator said |
|---|---|---|
| 0–120 s | 1.05 MiB/s | 3.00 MiB/s |
| 120–240 s | 0.86 MiB/s | 3.44 MiB/s |
| 240–361 s | 0.58 MiB/s | 2.38 MiB/s |
| 361–481 s | 0.54 MiB/s | 0.85 MiB/s |
| 602–722 s | 1.55 MiB/s | 3.22 MiB/s |
| 842–963 s | 2.24 MiB/s | 3.51 MiB/s |

### What it found

**1. The estimator was biased high, a real bug.** It averaged per-sample
*rates*. Each 32 MiB fetch gives one slow sample carrying the 5–7 s request setup
plus several fast ones, and an average of rates lets the fast ones dominate even
though the slow one holds most of the time. It consistently reported ~2–3× the
real delivery rate, and the start plan would have promised smooth playback that
couldn't happen. **Fixed:** throughput is now a ratio of time-decayed sums (bytes
over seconds, 60 s half-life). A test reproduces the fetch pattern and asserts the
true rate.

**2. MEGA's own rate swung 4× within the run** (0.54 to 2.24 MiB/s per interval).
No estimate taken at t = 60 s can predict the next ten minutes to ±20 % when the
source varies this much, so that part of the acceptance criterion is not
achievable against MEGA. What the player does instead: it re-plans from every
2 s poll, so the countdown corrects itself, and it only starts when the
*current* plan says a smooth run is possible.

**3. After ~1.4 GB the account returned zero bytes to every request.** Other
accounts kept working, which fits MEGA's per-account free transfer quota. The
filler gave up after six failures, and a waiting viewer would have sat under a
frozen countdown. **Fixed:** the player now says MEGA has stopped sending data
and offers Try again, instead of counting down.

**Not yet re-measured** with the corrected estimator. Each ten-minute run costs
1–2 GB of an account's MEGA transfer quota, and today's measurements already
exhausted at least one account.

## Phase 4 — request reuse: implemented; live latency acceptance pending

The bridge now caches validated WebDAV URLs for 60 s by account, path and session
digest, and reuses successful auth verification for 30 s on `/content`. Account
checks remain live. Session changes, reconnect/logout and failed transfers
invalidate cached state. A stale endpoint gets one reconfiguration retry.

Both streaming hops retain bounded per-account HTTP clients and close them at
shutdown. One response closing must not close another active response's client.
Native content chunks are now 256 KiB. Resume responses are checked for the exact
remaining range and length before any resumed bytes are forwarded.

### Timing correction from the initial investigation

The earlier description of a fixed 5–7 s setup cost on every request was too
strong. Tiny reads exposed two different measurements:

- Direct WebDAV response headers arrived in roughly 0.3–0.6 ms, while successful
  64 KiB bodies took roughly 0.31–2.16 s, with one 20.59 s outlier.
- Some bridge responses returned 200 headers in roughly 37 ms but delivered
  **zero media bytes**. Those are failures, not fast seeks.
- The inspected WebDAV response had `Connection: close`. Reusing its HTTP client
  avoids reconstructing the client, but cannot force the upstream server to
  keep a TCP connection open.

Consequently URL caching removes repeated subprocess work, but has not been
shown to remove the entire provider-side delay. The under-300 ms warm media-byte
target remains unverified. No fixed speedup is claimed.

### Post-rebuild check

The rebuilt bridge and API health endpoints return ok. The bounded timing probe
used the documented `session: unused` shortcut, which only works when MEGAcmd
already has a restored login. After rebuilding, its requests returned **401**,
not media. These results are excluded from latency comparisons. A normal app
playback request must restore the session before repeating the small-range test;
this diagnostic failure alone does not establish that an account needs reconnecting.

The long Phase 3 ETA/quota-consuming rerun remains deferred separately.

## Controlled playback checks

The following results use synthetic data and a simulated provider. They do
not establish MEGA throughput, quota behavior or production playback latency.

Seven runs per case on Windows, Python 3.12, SQLite and the in-process HTTP
test client, comparing the Phase 2 commit `540552f` with the Phase 3 API.
The times are medians in milliseconds. The first two cases read 12 bytes at
offset zero after registering the viewer. The background probe is disabled.

| Measurement | Phase 2 | Phase 3 |
|---|---:|---:|
| Playback descriptor through first verified range, 250 ms provider delay | 539.3 | 288.3 |
| Repeat range from disk | 16.5 | 13.6 |
| Seek while a 500 ms provider read is pending, 100 ms delay on the new request | 616.5 | 124.1 |
| Opening requests per run | 2 | 1 |

The repeated disk read varies by a few milliseconds between runs. The
larger differences reflect one fewer provider setup and cancellation of a
superseded read. These are small deterministic fixtures. To repeat, run
`python -m pytest -q -s tests/bench.py` in `services/api` with the development
dependencies. For the baseline, use that same benchmark file in a separate
checkout of `540552f`.

The frontend CI job runs the production web build in Chrome against a local
API, a temporary database and a silent 16-second VP8 test pattern. The
provider waits 250 ms before streaming 64 KiB chunks at 40 ms intervals.
The test reports click-to-frame time, forward and backward seek-to-frame
times, waiting events outside seeks and provider calls. Browser seeks may
use decoded or buffered data, so the test also checks an independent
authenticated 64 KiB range against the source. See the frontend job log for
each run. No credentials, browser profile or MEGA transfer quota are needed.

The player shares the opening cache fill for up to one second before falling
back to a small header read. It waits at most 300 ms for advisory cache status,
accounts for playback speed while estimating buffer needs, and commits
pointer seeks on release. The preliminary header check still requires an
eligible container and the full codec probe still runs in the background.

### Live acceptance still pending

Use a signed-in Cloudway instance connected to MEGA and an authorized test
video. Record initial cache coverage and use the same video, start position,
playback rate and network for comparisons. Measure through actual decoded
frames, count stalls after playback starts and separate previously cached
seeks from uncached seeks. Confirm the range payload and cache-hit header
before reporting disk latency. Avoid clearing offline copies. Longer runs
consume account transfer quota.

## How to reproduce

Docker must be running and the bridge healthy (`curl http://127.0.0.1:8100/health`).
Use `MSYS_NO_PATHCONV=1` in Git Bash or `/paths` get rewritten.

```bash
# Line speed, for comparison against whatever MEGA gives.
curl -s -m 120 -o /dev/null "https://speed.cloudflare.com/__down?bytes=25000000" \
  -w "speed=%{speed_download} B/s\n"

# Ranged read through the bridge. ACCOUNT is the cloud account UUID; the bridge
# reuses the cached MEGAcmd session, so the session field is not read here.
BODY=$(python -c "import json,sys; print(json.dumps({'account_key':sys.argv[1],
  'session':'unused','path':sys.argv[2],'offset':0,'length':8388608}))" "$ACCOUNT" "$PATH_ON_MEGA")
curl -s -m 300 -o /dev/null -X POST http://127.0.0.1:8100/content \
  -H 'Content-Type: application/json' -d "$BODY" \
  -w "total=%{time_total}s ttfb=%{time_starttransfer}s speed=%{speed_download} B/s\n"

# Native transfer path, to prove whether WebDAV is implicated.
docker compose exec -T -u mega -e HOME=/data/<sha256(account_key)[:20]> mega \
  bash -c 'timeout 20 mega-cat "<path>" 2>/dev/null | dd of=/dev/null bs=1M 2>&1 | tail -1'
```

## Interpreting a slow session

1. Compare the line speed against the bridge read. If both are slow, it is the
   network; if only the bridge is slow, it is MEGA or the account.
2. Compare `mega-cat` against the bridge read. If they match, the transport is
   fine and the cap is MEGA-side. Only a gap here implicates our code.
3. Check the account's measured rate on the accounts page (recorded from real
   transfers since Phase 0) before assuming a code fault.
