# Setup guide

This guide takes a fresh Windows machine to a running Cloudway, then covers daily
use, configuration, tests and troubleshooting. Follow the steps in order. Each one
ends with a check, so you know it worked before moving on.

## Background library sync

Run `alembic upgrade head` before starting the updated native API. The
Compose API applies migrations on startup. Use one API process and replica.

Choose **Sync selected** in Files to enqueue a scan and view progress.
The scan runs with the browser closed. Counts show what the current attempt
has found. The full index is committed only after a successful scan.
Provider timeouts, temporary outages and rate limits get up to two retries
after delays of 30 and 60 seconds. A restart resumes queued and retrying jobs
and starts any interrupted attempt over. Reconnect expired accounts before
syncing again.

In Accounts, choose a scheduled interval per account or leave it off.
The next run is due one interval after saving or completing a run.
Disabled accounts and accounts requiring reauthentication pause automatic
sync. Missed schedules run once after the API comes back online.

> **Supported path: native Windows development.** The web app and the API run
> directly on your machine, while Redis and the MEGA bridge run in Docker. The
> helper scripts are built for this path. For the container setup, see the
> [Docker Compose full stack](#9-docker-compose-full-stack).

## Contents

1. [What you are setting up](#1-what-you-are-setting-up)
2. [Prerequisites](#2-prerequisites)
3. [Install, step by step](#3-install-step-by-step)
4. [First run in the app](#4-first-run-in-the-app)
5. [Daily use](#5-daily-use)
6. [Configuration reference](#6-configuration-reference)
7. [Tests and quality checks](#7-tests-and-quality-checks)
8. [Troubleshooting](#8-troubleshooting)
9. [Docker Compose full stack](#9-docker-compose-full-stack)
10. [Resetting (destructive)](#10-resetting-destructive)

---

## 1. What you are setting up

| Piece | Runs where | Address | Purpose |
|---|---|---|---|
| Web app (Next.js) | Your machine | `http://localhost:3000` | The user interface |
| API (FastAPI) | Your machine | `http://127.0.0.1:8000` | Sign-in, accounts, file index, streaming, cache |
| PostgreSQL | Your machine | `localhost:5432` | Users, accounts, file index, watch progress |
| Redis | Docker | `127.0.0.1:6379` | Coordination and queue infrastructure |
| MEGA bridge (MEGAcmd + FFmpeg) | Docker | `127.0.0.1:8100` | Talks to MEGA; converts formats the browser can't play |
| Media cache | Your disk (`.cache\media`) | — | Local copy of what you stream, so replays and seeks are instant |

Redis and the bridge listen on loopback only. The bridge handles MEGA passwords
and session tokens, so it must never be exposed to your network.

---

## 2. Prerequisites

| Tool | Version | Check with |
|---|---|---|
| Windows | 10 or 11, PowerShell 5.1 or later | — |
| Node.js | **22 or 24** (the repo requires `>=22 <25`) | `node --version` |
| npm | 10 or later | `npm --version` |
| Python | **3.12 to 3.14** | `python --version` |
| PostgreSQL | A local server. 17 is recommended, matching the version `docker-compose.yml` pins | `psql --version` |
| Docker Desktop | Linux containers, and it must be **running** | `docker info` |
| Free disk space | About 20 GB on the drive holding the project, for the media cache (configurable) | — |
| A MEGA account | To connect and stream from | — |

Last verified with Node 24.13.1 and Python 3.14.3.

---

## 3. Install, step by step

### 3.1 Open the project folder

Open PowerShell in the project root. This path contains a space, so keep the
quotes:

```powershell
cd "D:\New folder\multi"
```

Run every command in this guide from here unless a step says otherwise.

### 3.2 Install the frontend dependencies

```powershell
npm install
```

**Check:** it finishes without errors and a `node_modules` folder exists.

### 3.3 Create the backend virtual environment

```powershell
cd services\api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
cd ..\..
```

The guide calls the environment's `python.exe` directly, so you never need to
activate it, and PowerShell's script execution policy can't get in the way.

**Check:** `services\api\.venv\Scripts\alembic.exe` exists. The setup script in
step 3.6 refuses to run without it.

### 3.4 Create the database

The setup script connects to an existing database, but it does not create one.
Create it first. Adjust the version folder to match your installation:

```powershell
& "C:\Program Files\PostgreSQL\17\bin\psql.exe" -U postgres -c "CREATE DATABASE cloudway;"
```

pgAdmin works too: **Databases → Create → Database**. Note the user, password and
database name; you need them in step 3.6.

**Check:** the command prints `CREATE DATABASE`.

### 3.5 Start Docker Desktop

Start Docker Desktop and wait until it reports that the engine is running.

**Check:**

```powershell
docker info --format "{{.ServerVersion}}"
```

This prints a version number. An error mentioning `dockerDesktopLinuxEngine`
means Docker isn't running yet.

### 3.6 Generate the configuration and run migrations

```powershell
npm run setup:dev
```

It asks for:

| Prompt | What to enter |
|---|---|
| PostgreSQL host | `localhost` (press Enter) |
| PostgreSQL port | `5432` (press Enter) |
| PostgreSQL user | Your PostgreSQL user, often `postgres` |
| PostgreSQL database | **The name you created in step 3.4.** The suggested default, `migration_tool`, is only a placeholder |
| PostgreSQL password | Your PostgreSQL password. Typing is hidden |

What it does:

- Writes `.env` in the project root. The file is git-ignored.
- Generates a random 48-byte `APP_SECRET_KEY`.
- Points Redis and `MEGA_SERVICE_URL` at the local Docker services.
- Validates the settings.
- Applies database migrations with `alembic upgrade head`.

**Check:** it ends with `Development environment configured successfully.`

> **Protect `.env`, and don't regenerate it casually.** `APP_SECRET_KEY` encrypts
> the stored MEGA sessions. If it changes, for example because you run
> `setup:dev` again and choose to replace `.env`, every connected MEGA account
> has to be reconnected. Never commit `.env` or share it.

### 3.7 Start everything

```powershell
npm run dev
```

This single command:

1. Stops leftover dev servers from earlier runs. Only this project's Node and
   Python servers on ports 3000 and 8000 are touched.
2. Adds any missing MEGA settings to `.env`.
3. Runs `docker compose up -d --build redis mega` and waits up to about a minute
   for the MEGA bridge to report healthy.
4. Starts the API on `127.0.0.1:8000` and the web app on `localhost:3000`
   together. The API reloads automatically when files under `services\api`
   change.

Keep this terminal open while you use the app. **Ctrl+C** stops the API and web
app; the Docker containers keep running.

### 3.8 Verify

In a second PowerShell window:

```powershell
curl.exe http://127.0.0.1:8000/api/v1/health   # {"status":"ok"}
curl.exe http://127.0.0.1:8000/api/v1/ready    # "ready", with a result per check: database, mega_bridge, media_cache
curl.exe http://127.0.0.1:8100/health          # {"status":"ok"}: MEGA bridge up
```

Use `curl.exe`, not `curl`. In Windows PowerShell 5.1, `curl` is an alias for
`Invoke-WebRequest`, which behaves differently.

Then open **http://localhost:3000**. Interactive API documentation is at
**http://localhost:8000/docs**.

---

## 4. First run in the app

1. **Create a Cloudway account** at `http://localhost:3000/register`. This
   account is only for Cloudway; it is separate from your MEGA login.
2. **Connect MEGA.** Go to **Accounts → Sign in to MEGA** and enter your MEGA
   email and password. The bridge uses the password once to sign in and never
   stores it; Cloudway keeps only an encrypted session. Aliases are numbered for
   you (`MEGA Main`, `MEGA Main (2)`, …), and **Edit alias** renames one.
   Repeat for each MEGA account.
3. **Sync** each account to build its file index. Syncing is read-only. Large
   accounts take a while, and each sync is bounded to 100,000 files and 10,000
   folders.
4. **Play something** from **Library**, which shows every account as one
   collection, or **Files**, which browses by folder.
5. Optionally, choose a theme and a layout density in **Settings**.

### What to expect from playback

MEGA limits how fast it sends data to free accounts. Measured rates on this
project ranged from about **0.5 to 3 MB/s**, varying by account and time of day.
When that is slower than a video needs, the player says so and offers:

- **Wait for smooth playback**, with a live countdown that updates as MEGA
  speeds up or slows down.
- **Start now**, which plays immediately but will pause to buffer.
- **Keep offline**, which saves the whole file to this computer.

Anything already cached plays from local disk, so replays and seeks back are
instant. Details are in [`docs/playback-performance.md`](docs/playback-performance.md).

---

## 5. Daily use

| Task | Command |
|---|---|
| Start everything | `npm run dev` (start Docker Desktop first) |
| Stop the API and web app | **Ctrl+C** in the `npm run dev` terminal |
| Stop the MEGA bridge | `npm run mega:down` |
| Stop Redis and the bridge | `docker compose stop redis mega` |
| Follow the bridge logs | `npm run mega:logs` |
| Rebuild the bridge after editing `services\mega\app.py` | `npm run mega:up` (it doesn't hot-reload) |
| Apply new database migrations | `cd services\api` then `.\.venv\Scripts\alembic.exe upgrade head` |
| Export every account's library to Excel | `npm run library:export` (writes `exports\cloudway-library-<date-time>.xlsx`; sync first for fresh data) |

**After a reboot**, start Docker Desktop first, then `npm run dev`. The first
request to each MEGA account after the bridge restarts restores that account's
session, which can take a few seconds.

**Two things to avoid:**

- Don't run `npm run build` while `npm run dev` is running. Both write to
  `apps\web\.next`, and the build kills the dev server. Stop dev first.
- Don't start a second API with `npm run dev:api` next to `npm run dev`. The
  stale server can keep answering with old code.

---

## 6. Configuration reference

All settings live in the root `.env`. Defaults come from
`services/api/app/core/config.py`. Restart `npm run dev` after changing a value.

### Core

| Variable | Default | Meaning |
|---|---|---|
| `APP_ENV` | `development` | `development`, `test` or `production`. Production refuses insecure cookies and placeholder secrets |
| `APP_SECRET_KEY` | **required**, at least 32 characters | Encrypts stored MEGA sessions. Changing it means reconnecting every account |
| `DATABASE_URL` | **required** | Async URL, `postgresql+asyncpg://user:pass@host:5432/db` |
| `ALEMBIC_DATABASE_URL` | — | Sync URL for migrations, `postgresql+psycopg://…` |
| `METRICS_TOKEN` | unset | Bearer token for `GET /api/v1/metrics`; unset disables it |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS` | `10`, `10`, `10` | PostgreSQL connection pool |
| `CORS_ORIGINS` | `["http://localhost:3000"]` | JSON list of allowed web origins. `*` is rejected |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000/api/v1` | Where the web app calls the API |

### Sessions and cookies

| Variable | Default | Meaning |
|---|---|---|
| `COOKIE_SECURE` | `true` (`setup:dev` writes `false` for local HTTP) | Must be `true` in production |
| `COOKIE_SAMESITE` | `lax` | `lax`, `strict` or `none` |
| `SESSION_TTL_SECONDS` | `604800` (7 days) | Session lifetime, 300 to 2,592,000 |
| `SESSION_COOKIE_NAME`, `CSRF_COOKIE_NAME` | `multi_session`, `multi_csrf` | Cookie names |

### MEGA

| Variable | Default | Meaning |
|---|---|---|
| `MEGA_SERVICE_URL` | unset (`setup:dev` writes `http://127.0.0.1:8100`) | When set, the API uses the containerized bridge |
| `MEGA_SERVICE_TIMEOUT_SECONDS` | `120` | Upper bound per bridge call, 5 to 600 |
| `MEGA_SYNC_MAX_ITEMS`, `MEGA_SYNC_MAX_FOLDERS` | `100000`, `10000` | Per-sync limits |
| `MEGACMD_POC_ENABLED`, `MEGACMD_EXECUTABLE_DIRECTORY`, `MEGACMD_COMMAND_TIMEOUT_SECONDS` | `false`, …, `20` | Legacy Windows session-import path, used only when `MEGA_SERVICE_URL` is unset |

### Playback, conversion and cache

| Variable | Default | Meaning |
|---|---|---|
| `MEDIA_PROBE_TIMEOUT_SECONDS` | `60` | Upper bound for reading a file's media details |
| `TRANSCODE_MAX_GLOBAL`, `TRANSCODE_MAX_PER_USER`, `TRANSCODE_MAX_PER_ACCOUNT` | `2`, `1`, `1` | How many live conversions may run at once |
| `TRANSCODE_THREADS`, `TRANSCODE_CRF`, `TRANSCODE_IDLE_TIMEOUT_SECONDS` | `2`, `23`, `120` | FFmpeg threads, quality and idle cut-off |
| `MEDIA_CACHE_ENABLED` | `true` | Serve playback from the local disk cache |
| `MEDIA_CACHE_DIR` | `<project>\.cache\media` | Where cached media is stored |
| `MEDIA_CACHE_MAX_BYTES` | `21474836480` (20 GiB) | Cache size limit, at least 256 MiB |
| `MEDIA_CACHE_CHUNK_BYTES` | `16777216` (16 MiB) | Size of each file on disk |
| `MEDIA_CACHE_IDLE_SECONDS` | `1800` | Reclaims cache left behind by closed tabs |

The `TERABOX_*` settings exist but do nothing: TeraBox support is not
implemented (see `docs/terabox-integration.md`).

---

## 7. Tests and quality checks

**Frontend**, from the project root:

```powershell
npm run lint
npm run typecheck
npm run test
npm run build   # stop npm run dev first (see section 5)
```

**API**, from `services\api`:

```powershell
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy app
.\.venv\Scripts\python.exe -m pytest -q
```

**MEGA bridge**, from `services\mega`. It reuses the API's environment:

```powershell
..\api\.venv\Scripts\python.exe -m ruff check .
..\api\.venv\Scripts\python.exe -m pytest test_app.py -q
```

At the time of writing: **92 frontend, 719 API and 51 bridge tests**, all
passing. Tests use mocks and an in-memory SQLite database; they never touch a
real MEGA account, and they disable the media cache and point it at a temporary
folder.

---

## 8. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Player says **"The media service is not reachable"**, or the API returns `503 PROVIDER_UNAVAILABLE` | The MEGA bridge container is down, usually because Docker Desktop isn't running | Start Docker Desktop, then `npm run mega:up`, and check `curl.exe http://127.0.0.1:8100/health`. This doesn't mark your accounts as broken |
| `npm run dev` warns **"The MEGA service did not become healthy"** | The bridge failed to start | Read `npm run mega:logs` |
| **"Missing .env. Run 'npm run setup:dev'"** | Configuration was never generated | Do [step 3.6](#36-generate-the-configuration-and-run-migrations) |
| **"Backend virtual environment is missing"** | Step 3.3 was skipped | Do [step 3.3](#33-create-the-backend-virtual-environment) |
| `setup:dev` fails at the migration step | The database doesn't exist, or the credentials are wrong | Do [step 3.4](#34-create-the-database), then re-run `setup:dev` |
| `/ready` returns `not_ready` | A check in its `checks` object is `false` | `database`: start PostgreSQL. `mega_bridge`: `docker compose ps mega`. `media_cache`: the cache folder is not writable |
| API exits with "another process owns the media cache" | A second API process (often a stale `--reload` server) is running | Stop the other process; only one API process may own `.cache/media` |
| **Port 3000 or 8000 is already in use** | A server from another run is still up | `npm run dev` stops this project's leftover servers itself. For anything else, it prints the PID; inspect it with `Get-Process -Id <PID>` before stopping it |
| **A video takes long to start or keeps buffering** | MEGA is delivering slower than the video's bitrate | Use the player's Wait or Keep offline options. Check the account's measured speed on the Accounts page. See `docs/playback-performance.md` |
| **"MEGA has stopped sending data for this account"** | Most likely MEGA's free transfer quota for that account | Wait a few hours, or play from another account. **Try again** resumes when MEGA does |
| Files show **"Unavailable · account needs reconnecting"** | That account's MEGA session expired or was revoked | Click **Reconnect** and sign in to that account again |
| Every account broke after `setup:dev` was re-run | `.env` was replaced, so `APP_SECRET_KEY` changed | Reconnect each account (see the warning in step 3.6) |
| The disk is filling up | The media cache, which is capped at 20 GiB by default | Unsaved cache is deleted when the player closes and when the API restarts; **Keep offline** files stay. Lower `MEDIA_CACHE_MAX_BYTES`, or delete `.cache\media` while the API is stopped |
| Accented or special characters appear garbled after editing a file | The file was rewritten with PowerShell `Set-Content`/`Get-Content`, which misreads UTF-8 in 5.1 | Edit files in an editor, not with those cmdlets |

---

## 9. Docker Compose full stack

For local testing on amd64, use a fresh checkout with Docker Compose v2 and
free ports 3000, 8000, 8100 and 6379. Copy `.env.example` to `.env` and set
`APP_SECRET_KEY` to a unique random value of at least 32 characters. Keep
both database URLs pointed at `postgres:5432`. A native setup may have changed
them to localhost. Preserve any existing secrets and configuration.

From the repository root, run `docker compose up --build --wait`. The API
runs migrations before starting. Check http://localhost:8000/api/v1/ready
for database, bridge and cache readiness, then open http://localhost:3000.
Run `docker compose down` to stop the stack and retain named volumes.

CI checks these services with a fresh database. Live MEGA login, sync and
playback require separate testing. Keep a single API worker and replica.
The example database credentials and HTTP settings are for local use only.

### Cache cleanup

In **Settings → Media storage**, review the bytes used by your temporary
and offline media. The maximum is shared across users. Clearing temporary
files can interrupt playback. Disconnecting an account also removes its
offline copies and watch progress. If a sync is in progress, wait for it to
finish and retry the disconnect. A failed provider logout leaves the account
available to retry.

At startup and once a minute, Cloudway checks cached file IDs against the
database. Entries without a live file are removed, including old pins.
Temporary database failures defer this check. Files held open by another
process are retried on the next sweep. Use a separate cache directory for
each database so unrelated libraries cannot be mistaken for stale entries.

### PostgreSQL integration checks

The `postgres` job in `.github/workflows/ci.yml` uses an isolated PostgreSQL
17 service. To run its HTTP tests locally, use a dedicated empty database
named `cloudway_test`. From `services/api`, set `DATABASE_URL` to the test
database's asyncpg URL and `ALEMBIC_DATABASE_URL` to its psycopg URL. Check
both targets before running `alembic upgrade head`. Set
`CLOUDWAY_TEST_POSTGRES_URL` to the same asyncpg URL for the selected pytest
command in CI. Unset the test overrides afterwards. Each test uses an outer
transaction that rolls back at teardown.

The CI restore check uses synthetic data. Keep separate backups of your
actual database and application secret.

---

## 10. Resetting (destructive)

These can't be undone. Each one removes data.

| To reset | Do this | Consequence |
|---|---|---|
| Media cache | Stop the API, then delete `.cache\media` | Cached and Keep offline videos are removed; they re-download when played |
| MEGA bridge sessions | `docker compose down`, then `docker volume rm multi_mega_data` | Every MEGA account must be reconnected |
| Database | Drop and recreate the database, then re-run the migrations | **All** Cloudway users, accounts, file indexes and watch progress are deleted |
