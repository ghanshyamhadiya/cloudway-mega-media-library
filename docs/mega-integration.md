# MEGA integration and proof-of-concept plan

Status: a containerized Linux MEGAcmd service (`services/mega`) is implemented and is now the supported path for direct email/password login. The Windows adapter remains for local non-Docker development and session import only. Official documentation, the container build, local process evidence, and a connected read-only test account establish the behavior described below; they do not establish that the integration is complete or production-safe. Automated tests remain mock-only and contain no real credentials.

## Verified official facts

- The official [MEGA SDK](https://github.com/meganz/sdk) is a C++ client access engine with a public API, bindings/examples, and supported desktop/mobile platforms.
- Its README identifies [MEGAcmd](https://github.com/meganz/MEGAcmd) as an SDK-based higher-level interactive and scriptable application that can be driven from Python/PHP.
- [MEGAcmd User Guide v2.5.0](https://github.com/meganz/MEGAcmd/blob/master/UserGuide.md) says email/password login creates a session; the session remains until logout or it is killed elsewhere; a background command server persists; local cache includes account data and access-capable/session state; logout cleans cache; and the command interface has one logged-in entity at a time.
- The guide documents scripted listing/download operations. The official [WebDAV guide](https://github.com/meganz/MEGAcmd/blob/master/contrib/docs/WEBDAV.md) documents serving a file for streaming, local-only default binding, optional TLS, persisted configuration, and one server configuration.

Exact SDK authentication API, MFA behavior, pagination/change feeds, node-ID stability, rate limits, WebDAV production safety, resource usage, and safe multi-account topology are **UNKNOWN — REQUIRES PROOF-OF-CONCEPT**. Session restoration and a single-file WebDAV range request have limited live evidence below, but broader lifecycle, failure, and concurrency behavior still requires proof. Do not invent OAuth.

## Options to spike

1. **Dedicated C++ SDK service (preferred strategic candidate):** strongest control and typed events; highest build, binding, lifecycle and maintenance cost.
2. **Isolated MEGAcmd adapter (fastest evidence candidate):** official scriptable tool and WebDAV path; command parsing, process supervision, one-login server, cache, and WebDAV security complicate multi-tenancy.
3. **Official stable language binding:** select only if current official support, compatibility and maintenance are verified.

No unofficial wrapper is acceptable without a documented failure of official paths.

## Connection design under evaluation

If the chosen official path requires email/password, accept it only over TLS in a narrowly scoped endpoint, hold it transiently, redact it everywhere, and never persist it by default. Persist only the minimum encrypted session representation after verifying official restoration semantics. A better official authorization mechanism should replace this UX if found.

```mermaid
sequenceDiagram
  actor U as User
  participant FE as Frontend
  participant API as Backend
  participant O as Runtime orchestrator
  participant R as Isolated MEGA runtime
  participant M as MEGA
  participant V as Vault/DB
  participant Q as Queue
  U->>FE: Connect MEGA
  FE->>API: Secure provider-specific request
  API->>O: Allocate cloud-account isolation context
  O->>R: Start isolated client/cache
  R->>M: Authenticate using selected official mechanism
  M-->>R: Authenticated session
  R-->>API: Account metadata + opaque session result
  API->>V: Store encrypted session/reference
  API->>Q: Enqueue initial sync
  API-->>FE: Connected / syncing
  Note over API,R: Exact mechanism remains a POC decision
```

## Mandatory proof-of-concept

Use dedicated non-personal test accounts and pinned SDK/MEGAcmd versions.

1. Build and run each viable option in the target Linux container; record image size, dependencies, startup/shutdown and licensing/redistribution review.
2. Authenticate one account, list nodes, normalize IDs/timestamps/names, restart runtime, restore session, download known checksums, stream/seek a large media file, logout, and prove cache/session deletion.
3. Run two accounts concurrently with separate client instances, processes and cache directories; interleave list/download/logout/restart. Attempt deliberate cache/path mix-ups and verify zero cross-account output.
4. Measure memory/CPU/file descriptors/startup per idle and active account; test ten representative contexts and define eviction/restart limits.
5. Kill sessions remotely, rotate password/enable MFA where supported, interrupt transfers and corrupt/delete cache; document recovery and normalized errors.
6. Test pagination/change observation, rate responses, retries, range requests, cancellation, path quoting/Unicode, and WebDAV binding. WebDAV must remain loopback-only behind API authorization and must never expose its unauthenticated URL externally.
7. Threat review session material and local cache; verify filesystem permissions, encrypted storage strategy, secure deletion limitations and log redaction.

## Local Windows installation evidence

On 2026-08-11, the official 64-bit Windows MEGAcmd installer was downloaded from `https://mega.nz/MEGAcmdSetup64.exe`. Windows Authenticode validation reported a valid `Mega Limited` signature and SHA-256 `EB61CAFA63EC369AE15A81610E6C67D27398893CAE91B64E5FD87D632BF07724`. Silent installation completed successfully under `%LOCALAPPDATA%\MEGAcmd`; the scriptable help command returned the official command list, and an unauthenticated `whoami` returned `Not logged in` as expected.

This proves installation and command availability only. Source review also verified that `MEGACMD_WORKING_FOLDER_SUFFIX` creates `.megaCmd_<suffix>` working folders. The installed 2.5.2 command server nevertheless uses a shared named pipe: concurrent suffixed servers failed, so suffixes do **not** establish safe concurrent account isolation. Authentication, session export/restoration against a live account, file listing, download, streaming, logout cleanup, resource usage, and production multi-account isolation remain untested. No personal account credentials were used. The target Linux-container proof of concept remains mandatory before selecting the production adapter.

## Implemented containerized Linux service

`services/mega` builds from `debian:12-slim` and installs the official MEGAcmd Debian 12 package from `https://mega.nz/linux/repo/Debian_12/amd64/megacmd-Debian_12_amd64.deb` via `wget` plus `apt-get install` of the local `.deb`, so dependencies resolve through apt. FastAPI `0.116.1`, httpx `0.28.1`, Pydantic `2.11.7`, and Uvicorn `0.35.0` are pip-pinned with `--break-system-packages`. The image runs as the non-root `mega` user with `/data` owned by that user at mode `0700`, and bakes no credentials of any kind.

The internal FastAPI bridge listens on `0.0.0.0:8100` inside the container and exposes `GET /health` plus POST-only JSON `/connect`, `/check`, `/logout`, `/list`, and `/content`. Compose binds it to `127.0.0.1:8100` for native development; it must never be exposed on a routable interface. Sessions remain `SecretStr` request-body values and never appear in URLs or logs. `/list` runs the documented long listing. For `/content`, the bridge invokes official-beta `mega-webdav` without `--public`; MEGAcmd may establish a new ephemeral loopback port or return its persisted account endpoint because later port arguments are ignored by its one-server configuration. The bridge accepts exactly one plain-HTTP URL on numeric `127.0.0.1` with a valid explicit port and streams an internal httpx GET. The capability URL is never returned or logged.

Isolation and safety properties:

- Each `account_key` is mapped to `/data/<sha256(account_key)[:20]>`, created with mode `0700`, and injected as `HOME` into the child process environment. This is the documented Linux mechanism: MEGAcmd stores its cache, session state, and command-server socket under `$HOME/.megaCmd`, so distinct `HOME` values yield independent command servers rather than the shared named pipe observed on Windows.
- MEGAcmd does **not** prompt for a password when stdin is not a TTY; it fails with `Extra args required in non-interactive mode`. An stdin-based approach was therefore removed after testing. The documented non-interactive form `mega-login <email> <password>` is used instead, which makes the password visible in the container's process list while the short-lived child runs. This residual exposure is accepted because the container is single-purpose, non-root, single-tenant, and loopback-bound; a future direct SDK service would remove it. The password is never written to a log, disk, or the database, and all subprocess output is redacted against known secrets and truncated before it is inspected or raised.
- Subprocesses use `asyncio.create_subprocess_exec` with `shell=False`, an explicit minimal environment, and an `asyncio.wait_for` timeout that kills the child on expiry.
- Authentication first checks the account-specific cached session and falls back to `mega-login <session>` only when needed. Independent per-account command servers remain alive across `/connect`, `/check`, `/list`, and `/content`, avoiding teardown/restoration races. `/logout` performs provider logout and then stops that account's server. `mega-whoami` retries five times to tolerate the local IPC startup race.
- Identity comes from `mega-whoami`, whose output is shaped like `Account e-mail: user@example.com`; the email is extracted with a regex and normalized to lowercase. The session comes from `mega-session`, whose output may carry a `Your (secret) session is:` style prefix, so the last whitespace-separated token of the first plausible line is taken.
- `/connect` deliberately does **not** call `mega-logout` or stop the server, because the returned session and account-specific runtime are reused. Only `/logout` calls `mega-logout`; official behavior clears persisted WebDAV configuration, after which the bridge stops the command server.
- Per-`account_key` `asyncio.Lock` objects serialize concurrent requests for the same account while allowing different accounts to proceed in parallel. This is the principal advantage over the serialized Windows POC.
- A non-zero login exit status is reported as HTTP 401 with a generic message; timeouts as 504; runtime start failures as 503. No password or session token is ever logged.

`app/providers/mega_service.py` adapts this service. `MegaServiceProvider` uses `httpx.AsyncClient` with a configured base URL and timeout, places all secrets in JSON request bodies only, and maps safe provider errors. It advertises folder listing, individual download, and streaming; `list_root` delegates to `list_folder("/")`, and content uses a closing async context manager. Separate password-login and read-content Protocols keep the Windows `MegaCmdProvider` valid without claiming unsupported operations.

`MEGA_SERVICE_URL` (unset by default) and `MEGA_SERVICE_TIMEOUT_SECONDS` (default 120, bounded 5–600) configure the adapter. `get_mega_provider()` returns `MegaServiceProvider` when `MEGA_SERVICE_URL` is set and `MegaCmdProvider` otherwise. `POST /cloud-accounts/mega/connect` accepts an optional normalized-lowercase `email` and an optional `SecretStr` `password`; when both are present and the resolved provider supports `connect_with_password`, direct login is used, otherwise the request falls back to session import. The plaintext password exists only for the duration of that provider call. It is never persisted, returned, or logged, and no schema change was required.

### Verified versus unverified

Verified on this machine: the image builds; the container boots and `GET /health` returns `{"status":"ok"}`; `mega-version` reports `MEGAcmd version: 2.5.2.1: code 2050201`; with `HOME=/data/probe` MEGAcmd created `/data/probe/.megaCmd/` rather than writing to the service user's home, and an unauthenticated `mega-whoami` returned `Not logged in` as expected; the adapter's success, 401, timeout, 504, 503, connection-error, and malformed-body paths pass against `httpx.MockTransport`; and the API direct-login path passes against a fake provider.

The read-only implementation is unit-tested with mocked commands and `httpx.MockTransport`. Listing parsing is intentionally tied to the verified MEGAcmd 2.5.2.1 columns `FLAGS VERS SIZE DATE HANDLE NAME`; malformed non-header rows fail with 502. Names with spaces are preserved and paths use POSIX separators. Content tests cover full responses without `Range`, exact `bytes=0-1023`, open-ended offsets, strict loopback URL rejection, reuse of a persisted endpoint on a different valid loopback port, response metadata validation, and resource/lock cleanup without real network access.

Limited live evidence against a connected read-only test account proves the official-beta WebDAV path for the tested large file: the first `bytes=0-1023` request returned HTTP 206, `Content-Range: bytes 0-1023/3478156995`, `Content-Type: video/mp4`, `Content-Length: 1024`, `Accept-Ranges: bytes`, and exactly 1,024 bytes. A subsequent range timed out while the path remained listed on a prior random loopback port, matching the official behavior that WebDAV configuration is persisted/restored, only one server configuration exists per command server, and later port arguments are ignored. The bridge now preserves each account's command server and served paths so repeated watches, downloads, and seeks reuse that endpoint instead of racing teardown and recreation. Served paths accumulate until disconnect/logout clears WebDAV configuration or the account data/container volume is intentionally reset; no in-process cap is claimed because it would not bound persisted configuration across restarts. `mega-cat` on the same multi-gigabyte file produced no bytes for more than 120 seconds. The loopback WebDAV range proxy therefore replaces the old O(offset) read-and-discard implementation. Initial ephemeral port allocation still has a small bind race between releasing Python's reservation and MEGAcmd listening. Not verified: checksums, concurrent accounts under load, resource cost, MFA, or logout cache cleanup. Automated tests use no real MEGA credentials. Upload, rename, move, delete, bulk ZIP, and a download job queue are not implemented.

## Implemented Windows POC behavior (superseded for direct login)

The backend now exposes owned account metadata and MEGA connection/check/disconnect endpoints under `/api/v1/cloud-accounts`. Mutations require the application's existing double-submit CSRF token. Initial authentication is performed interactively in the official `MEGAcmdShell`, outside Cloudway. Connect accepts only a friendly display name, reads `whoami` and the opaque `session` output from the locally authenticated command server, logs neither, and quits the server without provider logout so the captured session remains valid. The MEGA password never enters the browser, API, subprocess arguments, logs, or database. Tests use a mocked process runner and do not authenticate externally; **live session import has not been tested or claimed**.

Before each operation, the POC stops any active MEGAcmd command server, starts the account-suffixed context, and serializes the complete operation behind one process-wide async lock. Health checks restore the encrypted session and quit without invalidating it. Disconnect alone performs provider logout to invalidate the session. The adapter uses `asyncio.create_subprocess_exec` (never `shell=True`), strict configured timeouts, bounded/redacted output, and a deterministic SHA-256-derived account suffix. The lock is mandatory because the installed Windows server's shared named pipe defeats concurrent suffixed-server isolation. It provides serialized POC behavior only, not production multi-account concurrency, cross-process serialization, or protection from an external MEGAcmd shell. A multi-worker deployment must not enable this adapter.

Configuration is `MEGACMD_EXECUTABLE_DIRECTORY` (defaulting to the current user's `%LOCALAPPDATA%/MEGAcmd` equivalent), `MEGACMD_POC_ENABLED` (default `false` and rejected on non-Windows platforms), and `MEGACMD_COMMAND_TIMEOUT_SECONDS`. The advertised capabilities are connection check and disconnect only. Root listing remains disabled because no safely parseable structured output contract was established. Download and streaming are not implemented or advertised.

Account metadata is stored only in prefixed `cloudway_cloud_accounts` and `cloudway_cloud_credentials` tables. The latter contains an AES-256-GCM versioned envelope for the opaque session, never a MEGA password. Its random nonce and authenticated additional data bind ciphertext to cloud-account UUID, provider, and credential type. For this development POC only, a fixed 256-bit key is domain-separated and SHA-256-derived from `APP_SECRET_KEY`. Production must use KMS-backed envelope encryption, rotation, audit controls, and a proven isolated runtime topology.

Repeated connection of the same normalized provider identity for one application user updates the existing account/credential rather than creating another row. Every read and mutation filters by the authenticated owner. API responses contain metadata and honest capabilities only; passwords, sessions, and encrypted payloads are never response fields. Disconnect restores/logs out the context where possible before deleting credential and account metadata through the ORM; it never removes arbitrary filesystem paths.

## Decision gate

Select a topology only if it proves account-scoped addressing, deterministic lifecycle, session restoration/logout, isolation under concurrency, required listing/download, acceptable resource cost, and safe streaming or a documented no-stream capability. Otherwise keep MEGA out of the MVP rather than claim support. Update ADR-005 with measurements and final decision.
