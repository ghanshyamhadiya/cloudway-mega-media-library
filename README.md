# Cloudway

**One library for many MEGA accounts, with a video player built for slow cloud
links.**

Cloudway connects several MEGA accounts and indexes them into a single
searchable collection. It streams video and audio in the browser through a
local disk cache, so playback reads from your own disk instead of waiting on
MEGA for every second of video. It is read-only by design: it never uploads,
renames, moves or deletes anything in your cloud storage.

> **Set it up:** follow [`SETUP.md`](SETUP.md) for a start-to-end installation
> guide, including troubleshooting.

---

## Contents

[Highlights](#highlights) ·
[Features](#features) ·
[How it works](#how-it-works) ·
[Design decisions](#design-decisions) ·
[Tech stack](#tech-stack) ·
[Project structure](#project-structure) ·
[Getting started](#getting-started) ·
[Configuration](#configuration) ·
[Operations](#operations) ·
[Deploying](#deploying) ·
[API overview](#api-overview) ·
[Quality](#quality) ·
[Known limitations](#known-limitations) ·
[Roadmap](#roadmap) ·
[Documentation](#documentation)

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
| Automated tests | — | **900 passing** (99 web, 750 API, 51 bridge) |

> The cache and start-plan changes made after those measurements (longer
> provider requests, a warm start on opening the player, a smarter fallback)
> are covered by tests but have not been re-measured against live MEGA yet.
> See [Known limitations](#known-limitations).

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
  closes. **Keep offline** saves a whole file permanently.
- **Smart start.** When the measured speed can't sustain a video, the player
  works out the wait needed for uninterrupted playback and offers **Wait for
  smooth playback** (a live film-leader countdown that starts playback by
  itself), **Start now** or **Keep offline**.
- **Visible cache.** Cached ranges are drawn as a teal rule under the seek bar.
- **Honest estimates.** While buffering, the player shows a measured estimate
  such as *"about 40 s for smooth playback at 1.4 MB/s"*.
- **Honest failures.** When MEGA stops sending data, most likely because the
  account's transfer quota ran out, the player says so and offers Try again
  instead of counting down.

### Interface

- **Projection Room** design: teal-black shadows lit by one tungsten-amber
  accent in the dark theme (the default), and warm paper with burnt orange in
  the light one. On the timeline, amber is what you have watched and teal is
  what is already saved on this computer. Titles are set in Instrument Serif,
  timecode and labels in Geist Mono.
- Light and dark themes, applied before the first paint so there is no flash.
- Comfortable and compact density.
- Responsive down to 320 px wide. The player's controls adapt to the available
  width, and fullscreen is always reachable.
- Motion: a library tile morphs into the player, curtains part as a video
  opens, the wait for smooth playback is a film-leader countdown, pages
  cross-fade, and content reveals on scroll. All of it respects the
  reduced-motion setting.
- Loading has its own look: placeholders are dark film frames with viewfinder
  crop marks and a lamp sweeping across them, actions show a ratcheting
  film-reel ring, and results being replaced get a strip of film feeding across
  the top. All are shaped like the real content, so nothing jumps when data
  arrives.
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
│   │                         motion, library, cinema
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
| Compose file with restart policies and health-gated startup | Ready, **never run end to end** |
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
| Web app | 99 (Vitest) | ESLint with zero warnings, TypeScript strict, production build |
| API | 750 (pytest) | ruff lint and format, mypy strict |
| MEGA bridge | 51 (pytest) | ruff |

The tests use mocks and an in-memory SQLite database; they never contact a real
MEGA account, and the database migrations are not exercised against PostgreSQL
by the test suite. Correctness-critical logic is also checked against
brute-force reference models. For example, the cache's byte-range arithmetic has
611 tests, 400 of which compare it with a plain bitmap model over random
histories, and the buffering wait is compared with a byte-by-byte simulation
across 500 random layouts.

CI (GitHub Actions) runs four jobs on every push and pull request: the API
(lint, format, types, tests with coverage, installed from the lockfile), the
MEGA bridge (on the Python version of its image), the web app (lint, types,
tests, build) and an image build that also checks the API image can import its
settings. Dependabot proposes dependency updates weekly.

---

## Known limitations

- **MEGA sets the speed.** No code change raises MEGA's per-account delivery
  rate or its free transfer quota. The cache and the start plan make that limit
  bearable and visible, not absent.
- **Recent speed work is unmeasured.** Longer provider requests, the warm start
  and the new fallback policy are tested with mocks but have not been compared
  against live MEGA. The warm-seek target (under 300 ms) is also unconfirmed.
- **One API process and one disk.** The cache, downloaders, conversion slots and
  rate-limit counters live in process memory, and the cache directory lock
  enforces a single owner. This is a deliberate trade-off, not a bug.
- **Library sync runs inside the request.** There is no background job queue, so
  a very large sync keeps the request open and a failed one is not retried.
- **The container stack has never been started end to end.** The crash caused by
  a path lookup is fixed, but the stack is unverified, and the image for the
  MEGA bridge is amd64 only.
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
2. **Background library sync** with progress, retry and an optional schedule.
3. **A production container deployment**: reverse proxy with automatic HTTPS,
   production environment template, ARM bridge image, database backups.
4. **Load testing**, to turn "one machine is enough for N viewers" from a guess
   into a number.
5. **Scaling beyond one server**: cache metadata and shared limits in Redis,
   media chunks in object storage, and routing each file's requests to the one
   server that owns its downloader.

Redis was removed from the application because nothing used it. It is the
intended tool for steps 2 and 5, and would be reintroduced then.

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
