<div align="center">

# 🎬 Cloudway

### One library for all your MEGA accounts, with a video player built for slow cloud links.

Index several MEGA accounts into one searchable, **read-only** collection and
stream it in the browser through a local disk cache, so playback reads from your
own disk instead of waiting on MEGA for every second of video.

<p>
  <img alt="Next.js 16" src="https://img.shields.io/badge/Next.js_16-000000?style=for-the-badge&logo=nextdotjs&logoColor=white">
  <img alt="React 19" src="https://img.shields.io/badge/React_19-20232A?style=for-the-badge&logo=react&logoColor=61DAFB">
  <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white">
  <img alt="Tailwind CSS 4" src="https://img.shields.io/badge/Tailwind_CSS_4-0F172A?style=for-the-badge&logo=tailwindcss&logoColor=38BDF8">
</p>
<p>
  <img alt="Python 3.12+" src="https://img.shields.io/badge/Python_3.12-3776AB?style=for-the-badge&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white">
  <img alt="SQLAlchemy 2" src="https://img.shields.io/badge/SQLAlchemy_2-D71F00?style=for-the-badge&logo=sqlalchemy&logoColor=white">
</p>
<p>
  <img alt="MEGAcmd" src="https://img.shields.io/badge/MEGAcmd-D9272E?style=for-the-badge&logo=mega&logoColor=white">
  <img alt="FFmpeg" src="https://img.shields.io/badge/FFmpeg-007808?style=for-the-badge&logo=ffmpeg&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white">
  <img alt="GitHub Actions" src="https://img.shields.io/badge/GitHub_Actions-2088FF?style=for-the-badge&logo=githubactions&logoColor=white">
</p>
<p>
  <a href="actions/workflows/ci.yml"><img alt="CI status" src="https://github.com/ghanshyamhadiya/cloudway-mega-media-library/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <img alt="strict types" src="https://img.shields.io/badge/types-strict-3178C6?style=flat-square">
  <img alt="read-only by design" src="https://img.shields.io/badge/cloud_access-read--only-F59E0B?style=flat-square">
  <img alt="license: none yet" src="https://img.shields.io/badge/license-not_chosen-lightgrey?style=flat-square">
</p>

[**Screenshots**](#screenshots) ·
[**Why it exists**](#why-cloudway-exists) ·
[**Case studies**](#case-studies) ·
[**Features**](#features) ·
[**Architecture**](#how-it-works) ·
[**Quick start**](#getting-started) ·
[**Docs**](#documentation)

<br>

<img src="docs/images/landing.png" alt="Cloudway landing page: a two-tone headline on a flat slate background" width="92%">

</div>

> [!TIP]
> **New here?** Read [Why Cloudway exists](#why-cloudway-exists) and the three
> [case studies](#case-studies) first; they explain the interesting engineering
> in a few minutes. To run it, follow [`SETUP.md`](SETUP.md).

---

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/images/library.png" alt="Library grid with a square-cornered poster outlined on hover"><br><sub><b>Library.</b> Every account in one searchable collection. Posters are outlined on hover.</sub></td>
    <td width="50%"><img src="docs/images/player.png" alt="Player with a white played rail and a grey saved-on-disk rule"><br><sub><b>Player.</b> White is what you have watched; the grey rule underneath is what is already saved on this computer.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/dock.png" alt="Video minimised to a corner dock over the library"><br><sub><b>Corner dock.</b> Minimise a video and it keeps playing while you browse. Same picture, never reloaded.</sub></td>
    <td width="50%"><img src="docs/images/leader-countdown.png" alt="A square countdown shown while the player buffers"><br><sub><b>Honest waiting.</b> When the link is too slow to play through, the wait is a countdown with a filling outline, not a spinner.</sub></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/images/library-light.png" alt="The light theme: off-white paper with near-black ink" width="60%"><br><sub><b>Light theme.</b> Off-white paper and near-black ink. The dark theme is the default.</sub></td>
  </tr>
</table>

<sub>Screenshots use generated demo data, not real files.</sub>

---

## Why Cloudway exists

Free MEGA accounts are generous with storage and stingy with speed. Three
things make watching your own files painful:

- 🐌 **MEGA sends about 0.5 to 3 MB/s**, while a 4K film can need over 1.5 MB/s.
  Streaming straight from MEGA stalls constantly.
- 🗂️ **Your files are split across accounts**, and there is no single place to
  search them all.
- 🔌 **MEGA has no player-friendly API.** The only official route is the
  command-line tool, MEGAcmd, which was never meant to feed a browser.

Cloudway puts one calm, searchable library over all your accounts, and builds
the playback around a hard fact: **it cannot make MEGA faster, so it makes sure
you never pay for the same bytes twice, and it tells you honestly how long to
wait.**

---

## Highlights

Every performance figure below was measured on this project. The method and the
raw numbers are in [`docs/playback-performance.md`](docs/playback-performance.md).

| | Before | Now |
|---|---|---|
| Time until the player can start an unprobed file | 74.0 s | **3.74 s** |
| Same file once its media details are known | 74.0 s | **17 ms** |
| Playing back cached parts of a video | ~1.4 MiB/s (MEGA's delivery rate) | **82 MiB/s** (local disk) |
| Cached bytes compared with a direct MEGA read | — | **Byte-identical** (SHA-256) |
| Automated tests | — | **921 tests** (105 web, 764 API, 52 bridge) |

> The cache and start-plan changes made after those measurements (longer
> provider requests, a warm start on opening the player, a smarter fallback)
> are covered by tests but have not been re-measured against live MEGA yet.
> See [Known limitations](#known-limitations).

---

## Case studies

Three problems that shaped the project, each with the evidence and the fix.
(The measurements are in [`docs/playback-performance.md`](docs/playback-performance.md).)

### 1 · "The video took 74 seconds to start"

| | |
|---|---|
| **Problem** | Opening a 3 GB MP4 ran a full media probe over MEGA's WebDAV before anything played. The viewer stared at a spinner for **74 seconds**. |
| **Why** | The probe has to read scattered parts of the file, and every read pays MEGA's slow, high-latency delivery. |
| **Idea** | "Can we start playing?" and "tell me everything about this file" are different questions. Only the first one blocks the viewer. |
| **Fix** | A **64 KiB header read** checks the container's magic bytes, so playback starts on a provisional descriptor. The slow full probe runs in the background, and the player picks it up on its next poll. |
| **Result** | **74.0 s → 3.74 s** on a cold file, and **17 ms** once the details are known. |

<br>

### 2 · "The provider is slower than the video"

| | |
|---|---|
| **Problem** | A 3 GB film that runs 32 minutes needs about **1.53 MB/s**. MEGA delivered about **0.5 MB/s**. No amount of buffering at the player can fix a supply that is lower than demand. |
| **What we measured first** | Eight parallel 1 MiB reads took 16.2 s; one sequential 8 MiB read took 15.7 s. **More connections do not help**, so the ceiling is MEGA's, not ours. |
| **Fix** | Stop fighting the ceiling and never pay it twice. One sequential background download per file fills a **chunked disk cache**, and the browser reads from disk. Seeking re-aims the download, and it fills in the part behind you so seeking back is instant. When the speed cannot sustain the video, the player works out the wait and shows it as a live countdown. |
| **A bug the tests caught** | The first wait estimate was **151% off**. It averaged per-sample *rates*, and the fast samples drowned out the slow one that held most of the time. The fix is a ratio of time-decayed sums (total bytes over total seconds), checked against a byte-by-byte simulation over 500 random layouts. |
| **Result** | Cached playback runs at **82 MiB/s** instead of MEGA's ~1.4, with bytes **identical** to a direct MEGA read (SHA-256). If MEGA stops sending because the account's quota ran out, the player says so instead of counting down forever. |

<br>

### 3 · "A few viewers could freeze the whole API"

| | |
|---|---|
| **Problem** | Every request borrowed a database connection and kept it until the *response body finished*. For a stream, download or live conversion, that is minutes or hours. SQLAlchemy's default pool holds 15 connections, so about **15 people watching at once would block sign-in, the library and progress saving for everyone**. |
| **Why it was invisible** | The tests ran on in-memory SQLite, which has no connection pool to exhaust. It surfaced in a design review, not a failing test. |
| **Fix** | Make the request's database session close **when the endpoint returns, before the body is sent**. Background tasks open their own short-lived sessions instead. Pool size and timeouts became settings, and `cloudway_db_connections_in_use` became a metric. |
| **Proof** | A regression test counts open sessions *while a stream is being sent*. It fails with the old behaviour (1 open) and passes after the fix (0 open); I confirmed that by temporarily reverting the fix. |
| **Result** | Long streams no longer hold database resources, so viewer count stops being limited by the pool. |

> [!NOTE]
> A pattern runs through all three: **measure before designing, make the
> failure visible to the user, and write the test that fails without the fix.**

---

## Features

### Accounts

- **Many MEGA accounts side by side.** Sign in with email and password; the
  password is used once and never stored.
- **Isolated sessions.** Each account gets its own MEGAcmd home directory
  inside the bridge container, so accounts never share state.
- **Automatic aliases.** New accounts are named `MEGA Main`, `MEGA Main (2)`,
  and so on without collisions. Any alias can be renamed.
- **Health you can see.** Each account shows whether it is connected, degraded
  or needs reconnecting, plus its measured download speed.
- **Test and disconnect** any account from the Accounts page. Disconnecting
  logs out of MEGA and removes the stored credentials.

### Library and file browser

- **One collection** across every account, searchable in one box.
- **Filters and sorting:** content type (all, video, audio), item kind (files,
  folders), per-account selection, and sort by name or newest.
- **Three layouts:** grid, compact and list, with MEGA's own thumbnails and
  hover previews.
- **Folder browsing** with breadcrumbs.
- **Pagination** of up to 500 items per page.
- **Safe indexing.** Syncing is read-only and bounded to 100,000 files and
  10,000 folders per run. It is idempotent, it only removes entries after a
  scan that completes (so a failed sync never makes files disappear), and a
  second sync of an account that is already syncing is refused.
- **Downloads.** Any single file can be downloaded through the browser, and
  interrupted downloads resume via HTTP range requests. A file that is already
  saved on this computer downloads from local disk and spends none of the
  account's MEGA transfer quota.
- **Excel export.** `npm run library:export` writes one workbook covering every
  account. **Summary** gives per-account totals, **Hierarchy** is a collapsible
  folder tree with each item's account email, and **Files** is a filterable
  table of every file.

### Video and audio player

- **Native streaming** with byte-range seeking for browser-playable formats.
- **Live conversion** with FFmpeg for formats the browser can't play. It is
  concurrency-limited, kept alive by heartbeats, and cancelled when the player
  closes.
- **Resume where you left off.** Progress is saved on the server, and a
  "Continue watching?" prompt offers Resume or Start over.
- **Subtitles:** embedded text tracks (SubRip, ASS/SSA, mov_text, WebVTT, TTML)
  and sidecar files next to the video (`.srt`, `.vtt`, `.ass`, `.ssa`),
  delivered as WebVTT.
- **Viewing modes:** a full-bleed player with controls over the picture,
  fullscreen, picture-in-picture, and a **corner dock**: minimise a video and
  it keeps playing while you browse accounts, files or settings. The dock is
  the same picture, never reloaded, and expands back with a morph.
- **Playback controls:** speed from 0.5× to 2×, previous and next video, and a
  playback details panel.
- **Keyboard shortcuts:**

  | Key | Action |
  |---|---|
  | `Space` / `K` | Play or pause |
  | `←` / `J`, `→` / `L` | Seek back or forward 10 seconds |
  | `M` | Mute |
  | `F` | Fullscreen |
  | `P` | Picture-in-picture |
  | `I` | Minimise to the corner dock, or expand again |
  | `Shift+P`, `Shift+N` | Previous or next video |
  | `Esc` | Close settings, then the player |

- **Clear errors.** The player tells apart a session that needs reconnecting,
  MEGA rate limiting, the media service being down and a dropped network. Each
  gets its own message and action. After a network drop it reconnects at the
  position you were watching.

### Smooth playback on slow links

MEGA limits how fast it sends data to free accounts. Measured rates ranged from
about 0.5 to 3 MB/s, while a 4K film can need more than 1.5 MB/s. Cloudway
can't raise that ceiling, so it is designed to never pay it twice and to be
honest about waits:

- **Fast start.** A 64 KiB header read confirms the format, playback starts on
  that, and the slow full analysis finishes in the background. Opening the
  player also starts the background download at once, so MEGA's setup delay
  overlaps with the format check instead of following it.
- **Local disk cache.** One sequential background download per file feeds a
  chunked on-disk cache, and the browser reads from disk. Seeking moves the
  download to the new position. When it reaches the end, it fills in the part
  behind you, so seeking back is instant.
- **Few, long provider requests.** Each request to MEGA pays a setup delay before
  its first byte, so the downloader asks for up to 256 MiB at a time rather
  than starting a new request every 32 MiB.
- **A fallback that doesn't fight the download.** A direct request to MEGA would
  share the account's capped speed with the background download and cache
  nothing. The player therefore waits for a download that is heading for the
  requested bytes, and only falls back to a direct request when the download
  has failed or the cache is full.
- **Session-only by default.** The cache is limited to 20 GiB, least recently
  used entries are evicted first, and a file's cache is deleted when its player
  closes. **Keep offline** retains a file across restarts while it remains indexed.
- **Settings → Media storage** shows your cached bytes and lets you clear
  temporary files while keeping offline copies. Disconnecting an account
  removes its index, credentials, progress and local copies. A completed
  sync removes cached copies of files that disappeared from the provider.
  Neither operation deletes files from MEGA.
- **Smart start.** When the measured speed can't sustain a video, the player
  works out the wait needed for uninterrupted playback and offers **Wait for
  smooth playback** (a live countdown that starts playback by
  itself), **Start now** or **Keep offline**.
- **Visible cache.** Cached ranges are drawn as a grey rule under the seek bar.
- **Honest estimates.** While buffering, the player shows a measured estimate
  such as *"about 40 s for smooth playback at 1.4 MB/s"*.
- **Honest failures.** When MEGA stops sending data, most likely because the
  account's transfer quota ran out, the player says so and offers Try again
  instead of counting down.

### Interface

- **Black-and-white** design: flat, quiet and square by rule. No gradients,
  no glows, no textures; near-black and off-white (never pure #000 on #fff),
  greyscale only, with a single muted red kept for errors; and square corners
  everywhere. Depth comes from one-pixel borders and tone steps. On the
  timeline, white is what you have watched and a grey rule is what is already
  saved on this computer. One typeface family (Geist) with a mono face for times and
  labels.
- Light and dark themes, applied before the first paint so there is no flash.
- Comfortable and compact density.
- Responsive down to 320 px wide. The player's controls adapt to the available
  width, and fullscreen is always reachable.
- Motion is short and settles without overshoot: a library tile morphs into
  the player, pages cross-fade, and content rises a few pixels into place. All
  of it respects the reduced-motion setting.
- Loading is flat too: placeholders are plain blocks of surface tone that
  breathe slowly, running actions show a small square that ticks a quarter turn
  at a time, and results being replaced get a thin bar running along the top.
  All are shaped like the real content, so nothing jumps when data arrives.
- Keyboard-first: visible focus rings, a focus trap inside the player, and
  touch targets sized to WCAG 2.2.

### Security

- **Passwords** are hashed with Argon2id.
- **Sign-in is rate limited.** Failed logins are limited per email and per
  address, and registrations per address. Clients get `429` with `Retry-After`,
  and even a correct password waits while blocked, so the limit never reveals a
  right guess.
- **Sessions** are random opaque tokens, stored only as SHA-256 digests.
- **Cookies** are HttpOnly with a configurable SameSite policy, and they must
  be Secure in production.
- **CSRF protection:** every state-changing request carries a double-submit
  token.
- **MEGA sessions** are encrypted with AES-GCM. Each ciphertext is bound to its
  account, provider and credential type, so it can't be swapped onto another
  account.
- **MEGA passwords** are used once to sign in and never written to disk, logs
  or the database.
- **The bridge** listens on loopback only. Its internal WebDAV capability URLs
  are validated, never returned to clients and never logged.
- **Ownership** is checked on every account, file and cache endpoint. The
  process-wide cache listing is filtered by owner, so it can't reveal other
  users' files.
- **Security headers** (`nosniff`, no framing, no referrer, and HSTS in
  production) are sent by both the API and the web app. A Content-Security-Policy
  is not set yet; see [Known limitations](#known-limitations).
- **Logs** are structured and contain no request bodies, credentials or query
  strings.
- **Media responses** are sent with `Cache-Control: private, no-store` and
  `nosniff`.
- **Production mode** refuses to start with insecure cookies, a placeholder
  secret, or a short metrics token.

See [`docs/security-model.md`](docs/security-model.md) for the threat model.

### Reliability

- **Stable error codes.** Provider errors map to fixed codes and HTTP statuses,
  for example `REAUTH_REQUIRED` → 401, `RATE_LIMITED` → 429,
  `PROVIDER_UNAVAILABLE` → 503 and `PROVIDER_TIMEOUT` → 504.
- **Outages are kept separate from account health.** When the service itself
  is down, accounts are not marked as broken.
- **Interrupted transfers resume.** The bridge resumes a cut-off download, and
  a resumed range is only forwarded after its byte range and length have been
  verified.
- **Honest responses from the cache.** A cached response only promises bytes
  that are already on disk, so its declared length is always met.
- **Streams don't hold database connections.** The request's database session
  is closed before a response body is sent, so a handful of long streams can't
  exhaust the connection pool and stall everything else.
- **One owner per cache.** The cache directory is protected by an OS lock. A
  second API process (for example a stale `--reload` server) refuses to start
  instead of deleting media the first is still serving.
- **Efficient requests.** The bridge caches WebDAV endpoints and verified
  sessions for a short time and reuses HTTP clients per account. Anything that
  becomes stale is invalidated and retried once.

---

## How it works

```mermaid
flowchart LR
    B[Browser] -->|UI| W[Next.js web app<br/>:3000]
    B -->|REST and media ranges| A[FastAPI API<br/>:8000]
    A --> P[(PostgreSQL<br/>users · accounts · index · progress)]
    A --- F[Background filler<br/>one per playing file]
    F --> C[[Media cache<br/>chunks on local disk]]
    A --> C
    F -->|internal HTTP, loopback only| M[MEGA bridge :8100<br/>MEGAcmd + FFmpeg<br/>Docker]
    A -->|metadata, thumbnails, conversion| M
    M --> G[(MEGA cloud)]
```

How a video plays:

1. The player asks `GET /files/{id}/playback` for a playback descriptor. This
   is answered from a quick header check while the full media probe runs in the
   background, and the first background download starts at the same moment.
2. The browser's media element requests `GET /files/{id}/stream` with a
   `Range` header. The API answers from the disk cache. If those bytes are not
   there yet, it points that file's single background download at the
   requested position and replies as soon as they arrive.
3. The player polls `GET /files/{id}/cache` for cached ranges and measured
   speed. These drive the start plan, the timeline's cached rule and the
   buffering estimates.
4. Formats the browser can't decode go through `GET /files/{id}/transcode`
   instead: FFmpeg in the bridge produces fragmented MP4 in real time.

What lives where:

| Data | Stored in |
|---|---|
| Users, login sessions, connected accounts (encrypted credentials), the file and folder index, thumbnails, media details, subtitles, watch progress | PostgreSQL |
| Video and audio bytes | Chunk files on the API's local disk, with a `meta.json` per title |
| Active downloads, measured speeds, conversion slots, rate-limit counters | API process memory |
| Logged-in MEGA sessions | The bridge's data volume |

---

## Design decisions

The choices that shaped the project, and why. Each is recorded with its
evidence in [`docs/`](docs) and the [ADRs](docs/adr).

- **Accept the provider's ceiling instead of fighting it.** Measurements showed
  MEGA delivers about 0.5 MB/s per free account on a line that does 8.4 MB/s,
  and that parallel connections add nothing. So the design is to never pay the
  slow path twice (a disk cache, one sequential downloader per file) and to be
  honest about waits, not to try to speed it up.
- **Disk, not memory, for media bytes.** The disk already serves about 50× faster
  than any video needs, and the operating system keeps hot files in RAM anyway.
  Chunk files instead of one sparse file, because NTFS would reserve a whole
  22 GB file at once; which bytes are real comes only from the extents in
  `meta.json`, never from file presence.
- **A single API process, on purpose.** The cache and its downloaders hold state
  in memory, which keeps the playback path simple and fast. The cache directory
  lock enforces it. The path to several servers is described under
  [Roadmap](#roadmap).
- **No framework magic around the provider.** Provider failures are typed
  errors with stable codes, so the player can say "reconnect", "rate limited"
  or "service down" instead of a generic failure.
- **Measure, then trust.** The buffering estimator was found to run 2-3× too
  optimistic, was fixed by switching from averaging rates to a ratio of
  time-decayed sums, and is checked against a byte-by-byte simulation.
- **Read-only by construction.** There is no code path that writes to a cloud
  account.

---

## Tech stack

| Layer | Technology |
|---|---|
| **Web app** | <img alt="Next.js 16" src="https://img.shields.io/badge/Next.js_16-000000?style=for-the-badge&logo=nextdotjs&logoColor=white"> <img alt="React 19" src="https://img.shields.io/badge/React_19-20232A?style=for-the-badge&logo=react&logoColor=61DAFB"> <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white"> <img alt="Tailwind CSS 4" src="https://img.shields.io/badge/Tailwind_CSS_4-0F172A?style=for-the-badge&logo=tailwindcss&logoColor=38BDF8"> <img alt="TanStack Query" src="https://img.shields.io/badge/TanStack_Query-FF4154?style=for-the-badge&logo=reactquery&logoColor=white"> |
| **API** | <img alt="Python" src="https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white"> <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white"> <img alt="Pydantic" src="https://img.shields.io/badge/Pydantic-E92063?style=for-the-badge&logo=pydantic&logoColor=white"> <img alt="SQLAlchemy 2" src="https://img.shields.io/badge/SQLAlchemy_2-D71F00?style=for-the-badge&logo=sqlalchemy&logoColor=white"> <img alt="Alembic" src="https://img.shields.io/badge/Alembic-6BA81E?style=for-the-badge&logo=python&logoColor=white"> |
| **Data** | <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white"> (asyncpg for the app, psycopg for migrations) |
| **MEGA bridge** | <img alt="Debian 12" src="https://img.shields.io/badge/Debian_12-A81D33?style=for-the-badge&logo=debian&logoColor=white"> <img alt="MEGAcmd" src="https://img.shields.io/badge/MEGAcmd-D9272E?style=for-the-badge&logo=mega&logoColor=white"> <img alt="FFmpeg" src="https://img.shields.io/badge/FFmpeg-007808?style=for-the-badge&logo=ffmpeg&logoColor=white"> <img alt="Docker" src="https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white"> |
| **Security** | Argon2id (pwdlib) · AES-GCM (cryptography) · CSRF double-submit tokens |
| **Quality** | <img alt="Vitest" src="https://img.shields.io/badge/Vitest-6E9F18?style=for-the-badge&logo=vitest&logoColor=white"> <img alt="pytest" src="https://img.shields.io/badge/pytest-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white"> <img alt="Ruff" src="https://img.shields.io/badge/Ruff-D7FF64?style=for-the-badge&logo=ruff&logoColor=261230"> <img alt="ESLint" src="https://img.shields.io/badge/ESLint-4B32C3?style=for-the-badge&logo=eslint&logoColor=white"> <img alt="GitHub Actions" src="https://img.shields.io/badge/GitHub_Actions-2088FF?style=for-the-badge&logo=githubactions&logoColor=white"> · mypy strict · pinned lockfiles |

---|---|
| Web app | Next.js 16, React 19, TypeScript (strict), Tailwind CSS 4, TanStack Query 5 |
| API | FastAPI, Pydantic Settings, SQLAlchemy 2 (async), Alembic, httpx |
| Data | PostgreSQL (asyncpg for the app, psycopg for migrations) |
| MEGA bridge | Debian 12 container, official MEGAcmd, FFmpeg, FastAPI |
| Security | Argon2id (pwdlib), AES-GCM (cryptography) |
| Quality | Vitest and Testing Library; pytest, ruff, mypy (strict); ESLint; GitHub Actions CI; pinned Python lockfiles |

---

## Project structure

```text
.
├── apps/web/                 Next.js web app
│   ├── app/                  Routes: library, files, accounts, dashboard,
│   │                         downloads, settings, login, register
│   ├── app/styles/           Design system: tokens, components, player, loaders,
│   │                         motion, library, front door
│   ├── components/           Media player, player host, app shell, forms
│   ├── lib/                  API client, buffer planning, formatting, transitions
│   └── __tests__/            Vitest component and unit tests
├── services/api/             FastAPI application
│   ├── app/api/v1/           Routes: auth, cloud accounts, files and playback, health
│   ├── app/services/         Sync, credential encryption, media cache,
│   │                         background filler, throughput, rate limiting
│   ├── app/providers/        MEGA bridge adapter (and the legacy Windows adapter)
│   ├── alembic/              Database migrations
│   ├── requirements*.lock    Pinned dependencies for the image and for CI
│   └── tests/                pytest suite
├── services/mega/            MEGA bridge (MEGAcmd + FFmpeg) and its tests
├── scripts/                  Windows setup and start scripts
├── docs/                     Design documents, ADRs, performance measurements
├── .github/                  CI workflow and Dependabot configuration
├── docker-compose.yml        Database, MEGA bridge and the full stack (see limitations)
├── SETUP.md                  Installation guide
└── AGENTS.md                 Working notes for contributors
```

---

## Getting started

In short, on Windows with Node.js 22 or 24, Python 3.12 to 3.14, PostgreSQL and
Docker Desktop installed and running:

```powershell
npm install
cd services\api; python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -e ".[dev]"; cd ..\..
npm run setup:dev   # writes .env and runs the database migrations
npm run dev         # starts the MEGA bridge, the API and the web app
```

Then open http://localhost:3000. Before `setup:dev`, create an empty PostgreSQL
database for it to use. [`SETUP.md`](SETUP.md) covers every step, including
that one.

> Redis is no longer used by the application. `npm run dev` may still start a
> Redis container for historical reasons; it can be ignored.

To install the exact dependency versions CI tests, use the lockfile instead of
the editable install: `pip install -r requirements-dev.lock` then
`pip install --no-deps -e .`.

---

## Configuration

Settings come from environment variables, read from `.env` at the repository
root. The most useful ones (see [`.env.example`](.env.example) for the full
list):

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development`, `test` or `production`. Production enforces secure cookies and a real secret |
| `APP_SECRET_KEY` | At least 32 characters; encrypts stored MEGA sessions |
| `DATABASE_URL` | `postgresql+asyncpg://…` for the app; migrations derive a `+psycopg` URL from it |
| `CORS_ORIGINS` | Explicit list of allowed web origins (wildcards are rejected) |
| `COOKIE_SECURE`, `COOKIE_SAMESITE` | Session cookie policy |
| `MEGA_SERVICE_URL` | The bridge, for example `http://127.0.0.1:8100` |
| `MEDIA_CACHE_DIR`, `MEDIA_CACHE_MAX_BYTES` | Where the cache lives and its cap (default 20 GiB) |
| `TRANSCODE_MAX_GLOBAL` / `_PER_USER` / `_PER_ACCOUNT` | Live-conversion concurrency limits |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS` | PostgreSQL connection pool |
| `METRICS_TOKEN` | Enables `GET /api/v1/metrics`; unset disables it. At least 32 characters in production |
| `NEXT_PUBLIC_API_URL` | The API's public URL, fixed into the web build |

---

## Operations

| Endpoint | Use |
|---|---|
| `GET /api/v1/health` | Liveness: the process is up |
| `GET /api/v1/ready` | Readiness, with a result per check: `database`, `mega_bridge` (when configured), `media_cache` (writable). Returns 503 if any fails |
| `GET /api/v1/metrics` | Prometheus text, with `Authorization: Bearer <METRICS_TOKEN>` |

Metrics include cache size and cap, cache entries and pinned titles, active
background downloads, ranges served from disk and fallbacks to the provider,
downloads served from disk, live conversions and syncs in progress, database
connections in use, and measured throughput per account (labelled by account id
only, never by email or file name).

Logs are JSON on stdout, one line per request with a request id that is also
returned in `X-Request-ID`.

---

## Deploying

The supported setup today is native Windows, described in
[`SETUP.md`](SETUP.md). A single-VM container deployment (for example on Oracle
Cloud's free tier) is planned but not packaged. What it needs, and what is
already in place:

| | Status |
|---|---|
| API image with pinned dependencies, a healthcheck and a writable cache volume | Ready |
| Compose file with restart policies and health-gated startup | Startup checked in CI on Linux amd64 |
| Reverse proxy with automatic HTTPS (one domain for the web app and `/api`) | Not written |
| Production environment template and strong database password | Not written |
| ARM build of the MEGA bridge image (currently amd64 only) | Not done; needed for Oracle's free ARM machines |
| Database backups and restore drills | Not done |

Rules for any deployment: run **one** API process, keep the bridge and database
off public ports, serve everything over HTTPS (cookies are `Secure`), and set
the API to run behind the proxy with `--proxy-headers` so the rate limiter sees
real client addresses. See [`docs/deployment-architecture.md`](docs/deployment-architecture.md).

---

## API overview

The versioned API lives under `/api/v1`. Interactive documentation is served at
`http://localhost:8000/docs`. All state-changing requests need the CSRF header.

| Area | Endpoints |
|---|---|
| Health | `GET /health` · `GET /ready` · `GET /metrics` (token-protected) |
| Auth | `POST /auth/register` · `POST /auth/login` · `POST /auth/logout` · `GET /auth/me` (login and register return `429` when throttled) |
| Accounts | `GET /cloud-accounts` · `POST /cloud-accounts/mega/connect` · `GET`/`PATCH`/`DELETE /cloud-accounts/{id}` · `POST /cloud-accounts/{id}/test` · `POST /cloud-accounts/{id}/sync` (`409` if that account is already syncing) |
| Browse and search | `GET /files` (`q`, `media_type`, `kind`, `account_ids`, `sort`, `limit`, `offset`) · `GET /folders/{id}/children` · `GET /files/{id}` |
| Content | `GET /files/{id}/download` · `GET`/`HEAD /files/{id}/stream` · `GET /files/{id}/stream/probe` · `GET /files/{id}/thumbnail` |
| Playback | `GET /files/{id}/playback` · `GET /files/{id}/neighbors` · `GET`/`PUT /files/{id}/progress` · `GET /files/{id}/subtitles` · `GET /files/{id}/subtitles/{track}` |
| Live conversion | `GET /files/{id}/transcode` · `POST …/transcode/{operation}/heartbeat` · `POST …/transcode/{operation}/stop` |
| Media cache | `GET /files/{id}/cache` · `POST …/cache/open` · `POST …/cache/release` · `POST …/cache/prefetch` · `POST`/`DELETE …/cache/pin` · `DELETE /files/{id}/cache` · `GET /cache` · `DELETE /cache` |

---

## Quality

| Suite | Tests | Also enforced |
|---|---|---|
| Web app | 105 (Vitest) | ESLint, TypeScript strict, production build, Chrome playback smoke test |
| API | 764 (pytest) | ruff lint and format, mypy strict |
| MEGA bridge | 52 (pytest) | ruff |

The unit tests use mocks and an in-memory SQLite database. CI also applies
migrations to a fresh PostgreSQL database during the Compose smoke test.
No tests use a live MEGA account. Correctness-critical logic is also checked against
brute-force reference models. For example, the cache's byte-range arithmetic has
611 tests, 400 of which compare it with a plain bitmap model over random
histories, and the buffering wait is compared with a byte-by-byte simulation
across 500 random layouts.

CI (GitHub Actions) runs five jobs on every push and pull request: the API
(lint, format, types, tests with coverage, installed from the lockfile), the
MEGA bridge (on the Python version of its image), the web app (lint, types,
tests, build), a Compose smoke test and a PostgreSQL 17 integration job.
The PostgreSQL job reruns selected tests against the Alembic schema, including
a 1,000-file sync and disconnect. It also restores a dump into a separate
database and checks the migration revision and a synthetic record. These
reruns are included only once in the counts above. Dependabot proposes dependency updates weekly.

---

## Known limitations

- **MEGA sets the speed.** No code change raises MEGA's per-account delivery
  rate or its free transfer quota. The cache and the start plan make that limit
  bearable and visible, not absent.
- **Live MEGA latency is unverified for the latest changes.** The
  [controlled benchmarks](docs/playback-performance.md#controlled-playback-checks)
  use a delayed test provider. The live warm-seek target (under 300 ms)
  still needs a connected account.
- **One API process and one disk.** The cache, downloaders, conversion slots and
  rate-limit counters live in process memory, and the cache directory lock
  enforces a single owner. This is a deliberate trade-off, not a bug.
- **Library sync uses one worker.** Large scans queue behind the current
  account. The Files screen shows live file and folder counts while it scans.
- **The MEGA bridge image is amd64 only.** The Compose smoke test checks
  startup and readiness. Live account sync and playback still need manual testing.
- **Read-only.** There is no upload, rename, move or delete, and no bulk ZIP
  download.
- **MEGA only.** TeraBox support is planned but not implemented: its official
  API is partner-gated.
- **No Content-Security-Policy.** The theme is applied by an inline script
  before first paint, so a policy needs a per-request nonce first.
- **Windows-first tooling.** The setup and start scripts are PowerShell.
- **Buffer estimates assume an average bitrate.** Variable-bitrate video can
  still stall occasionally, and the estimate re-plans every few seconds because
  MEGA's speed swung 4× within a single measured run. The stall watchdog
  remains the safety net.

---

## Roadmap

In rough order of value:

1. **Measure the speed changes** against a live account and record the numbers
   in `docs/playback-performance.md`.
2. **Background library sync** is available from Files. Set a per-account
   interval in Accounts. Schedules are off by default.
3. **A production container deployment**: reverse proxy with automatic HTTPS,
   production environment template, ARM bridge image, database backups.
4. **Load testing**, to turn "one machine is enough for N viewers" from a guess
   into a number.
5. **Scaling beyond one server**: cache metadata and shared limits in Redis,
   media chunks in object storage, and routing each file's requests to the one
   server that owns its downloader.

Library sync stores jobs and schedules in PostgreSQL. Redis is a possible
dependency for coordinating multiple servers.

---

## Documentation

| Document | Covers |
|---|---|
| [`SETUP.md`](SETUP.md) | Installation, configuration, tests, troubleshooting |
| [`docs/architecture-overview.md`](docs/architecture-overview.md) | System architecture |
| [`docs/playback-performance.md`](docs/playback-performance.md) | Measured playback performance and how to reproduce it |
| [`docs/security-model.md`](docs/security-model.md) | Threat model and credential handling |
| [`docs/api-spec.md`](docs/api-spec.md) | REST API specification draft |
| [`docs/data-model.md`](docs/data-model.md) | Database model |
| [`docs/sync-design.md`](docs/sync-design.md) | Read-only metadata synchronisation |
| [`docs/download-stream-design.md`](docs/download-stream-design.md) | Downloads and media streaming |
| [`docs/mega-integration.md`](docs/mega-integration.md) | MEGA integration |
| [`docs/frontend-ux.md`](docs/frontend-ux.md) | Frontend UX and wireframes |
| [`docs/deployment-architecture.md`](docs/deployment-architecture.md) | Deployment architecture |
| [`docs/provider-capability-matrix.md`](docs/provider-capability-matrix.md) | What each provider supports |
| [`docs/terabox-integration.md`](docs/terabox-integration.md) | TeraBox plan (not implemented) |
| [`docs/adr/`](docs/adr) | Architecture decision records ADR-001 to ADR-008 |
| [`AGENTS.md`](AGENTS.md) | Working notes for contributors: rules the code relies on |

---

## Responsible use

Cloudway streams content that you store in your own MEGA accounts. How you use
it, and what you host, is subject to MEGA's terms of service and the laws that
apply to you. Keep the bridge on loopback: it handles MEGA passwords and
sessions.

## License

No license has been chosen yet. Until one is added, all rights are reserved by
the project owner.
