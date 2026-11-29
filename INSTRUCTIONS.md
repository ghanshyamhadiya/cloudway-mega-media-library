# INSTRUCTIONS.md — Unified Cloud Media Manager

## 0. Agent role

You are the lead product architect and senior full-stack engineer for this project.

Your task is to research, design, implement, test, and document a production-quality **Unified Cloud Media Manager** that lets a user connect multiple accounts from different cloud-storage providers and access their files from one application.

The first two providers are:

1. **TeraBox**
2. **MEGA**

The architecture MUST be provider-agnostic so additional providers can be added later without rewriting the core application.

Do not jump directly into implementation. First inspect the repository, identify the existing stack, verify current provider APIs/documentation, and produce an implementation plan. Then implement in small, testable phases.

---

# 1. Product definition

The product should behave like a personal unified file manager over multiple cloud providers.

A user should be able to:

- Create an account in our application.
- Sign in to our application.
- Connect one or more TeraBox accounts.
- Connect one or more MEGA accounts.
- Give each connected cloud account a friendly name.
- Enable/disable an account from the UI.
- See connection status and health.
- Browse folders and files across all connected accounts.
- Choose which connected accounts are included in the unified view.
- Search across selected accounts.
- Filter results by provider and account.
- See file metadata.
- Preview supported media where technically possible.
- Stream/play supported media where technically possible.
- Download individual files.
- Queue multiple downloads.
- Monitor sync and download progress.
- See provider-specific errors in a human-readable way.
- Reconnect accounts when authorization becomes invalid.
- Remove/disconnect a cloud account safely.

The application must **not copy every remote file into our own storage by default**.

Our database should primarily contain:

- Account metadata.
- Provider metadata.
- File/folder metadata.
- Synchronization state.
- Authorization/token/session metadata.
- Job state.
- User preferences.

Actual large media files should remain in the provider's storage unless a later product requirement explicitly introduces temporary/object storage.

---

# 2. Critical provider research

Before implementing any provider integration, verify its current official documentation.

Do not assume all cloud providers use OAuth in the same way.

## 2.1 TeraBox

Use the current official TeraBox Open Platform documentation as the source of truth.

Important verified behavior:

- TeraBox supports an authorization-code flow.
- The authorization callback returns an authorization code.
- The code is exchanged for an access token.
- The API also returns a refresh token.
- The access token currently has a 2-day validity period.
- The refresh token currently has a 30-day validity period.
- A refresh token is single-use.
- Successful refresh returns a new access token and a new refresh token.
- The previous access token becomes invalid shortly after successful refresh.
- The new refresh token retains the expiration time of the previous refresh token.
- TeraBox may provide a provider-specific API domain associated with a user's access token.
- TeraBox recommends caching that API-domain information for no more than one hour.
- TeraBox supports authorization through authorization-code mode and device-code mode; verify which mode is best for the final web/mobile UX.
- TeraBox requires application credentials such as `client_id`, `client_secret`, and its documented private secret/signing mechanism.

Source: official TeraBox Open Platform documentation.

### TeraBox implications

Do NOT tell users:

> "TeraBox stays connected forever."

Instead implement:

- Automatic access-token refresh.
- Safe storage of the latest refresh token.
- Single-flight/distributed locking around refresh.
- Reauthorization workflow when the provider's longer-lived authorization material has expired or been revoked.
- Clear connection health in the UI.

Because refresh tokens are single-use, this race must be prevented:

```text
Worker A -> refresh token X
Worker B -> refresh token X
Worker C -> refresh token X
```

Only one refresh operation may consume a given refresh token.

The refresh operation must atomically replace:

```text
old_access_token
old_refresh_token
old_expiry
```

with:

```text
new_access_token
new_refresh_token
new_expiry
```

Use a database transaction and/or distributed lock.

---

## 2.2 MEGA

Use MEGA's official SDK and official MEGAcmd documentation as the source of truth.

Important verified behavior:

- MEGA provides an official C++ SDK.
- The SDK includes bindings/examples for supported platforms.
- MEGAcmd is a higher-level command-line application built on the MEGA SDK.
- MEGAcmd supports scripting and non-interactive usage.
- MEGAcmd login establishes a MEGA session.
- A session can persist until logout or the session is killed elsewhere.
- MEGAcmd stores local cache/session-related state on the host.
- The MEGAcmd interface documents one logged-in entity at a time for the command interface.
- MEGA SDK exposes a client-access engine intended to power MEGA client functionality.

Source: official MEGA SDK GitHub repository and official MEGAcmd User Guide.

### MEGA integration requirement

Do NOT invent an OAuth flow if the official MEGA integration path used by this project does not provide one.

Design MEGA as its own provider implementation.

First determine the safest and most maintainable way to host MEGA SDK/MEGAcmd functionality in the backend environment.

Evaluate:

1. Direct C++ SDK integration through a dedicated service.
2. MEGAcmd server process with a controlled integration adapter.
3. Language bindings if stable and appropriate.
4. Isolation of MEGA session/cache state per connected account.
5. How multiple MEGA accounts can be handled safely and concurrently.
6. Streaming/download behavior.
7. Session persistence and logout semantics.
8. Containerization/deployment implications.
9. Resource usage for multiple concurrent MEGA accounts.

Do not assume that a single MEGAcmd process can safely represent all users/accounts concurrently. Prove the behavior from official documentation and testing.

---

# 3. Core product architecture

Use a provider abstraction.

The system should conceptually look like:

```text
                         USER
                           |
                           v
                +-----------------------+
                |   Web / Mobile UI     |
                |                       |
                | Accounts              |
                | Files                 |
                | Search                |
                | Preview / Stream      |
                | Downloads             |
                +-----------+-----------+
                            |
                           HTTPS
                            |
                            v
                +-----------------------+
                |      API Backend      |
                |      FastAPI          |
                +-----------+-----------+
                            |
             +--------------+--------------+
             |              |              |
             v              v              v
        Account        File/Media     Download/Job
        Service         Service         Service
             \              |              /
              \             |             /
               +------------+------------+
                            |
                    Provider Layer
                            |
                +-----------+-----------+
                |                       |
                v                       v
        TeraBox Connector        MEGA Connector
                |                       |
                v                       v
        TeraBox Open API           MEGA SDK/CLI
                |                       |
                v                       v
           TeraBox Cloud              MEGA
```

The most important architectural boundary is:

```text
Core application
       |
       v
CloudProvider interface
       |
       +---- TeraBoxProvider
       |
       +---- MegaProvider
       |
       +---- Future providers
```

The core application must not contain provider-specific logic scattered throughout business code.

---

# 4. Provider interface

Define a clear provider contract.

A conceptual interface can expose capabilities such as:

```python
class CloudProvider(Protocol):

    def connect(...): ...
    def disconnect(...): ...

    def get_account_info(...): ...

    def list_root(...): ...
    def list_folder(folder_id): ...

    def get_file(file_id): ...
    def get_folder(folder_id): ...

    def get_download_target(file_id): ...
    def get_stream_target(file_id): ...

    def download(...): ...
    def stream(...): ...

    def create_folder(...): ...
    def upload(...): ...

    def rename(...): ...
    def move(...): ...
    def delete(...): ...

    def refresh_auth(...): ...
    def check_connection(...): ...
```

Do not assume every provider supports every operation equally.

Add capability discovery:

```text
provider capabilities:

LIST
SEARCH
PREVIEW
STREAM
DOWNLOAD
UPLOAD
RENAME
MOVE
DELETE
CREATE_FOLDER
TRASH
SHARE
```

Each provider can report supported capabilities.

For example:

```json
{
  "stream": true,
  "download": true,
  "upload": false
}
```

The UI must use these capabilities instead of showing actions that the provider cannot support.

---

# 5. Authentication architecture

Separate the following concepts:

## A. Our application authentication

This authenticates the user into our product.

Possible implementation:

- Email/password + secure session.
- Or a user identity provider.
- Use HTTP-only secure cookies for web where practical.
- Use secure token storage for mobile.

## B. Cloud-provider authorization

This authorizes our application to access the user's cloud account.

Examples:

```text
Our App User
    |
    +-- TeraBox authorization
    |
    +-- MEGA session
```

These must never be treated as the same credential.

---

# 6. Credential/security requirements

Never store cloud-provider passwords in plaintext.

Avoid collecting passwords in our UI whenever the provider offers an official authorization flow.

For TeraBox:

- Use provider authorization.
- Store access/refresh material securely.
- Never expose provider secrets to the frontend.
- Never put `client_secret` or signing secrets in mobile app code.

For MEGA:

- Determine the safest supported session mechanism.
- Treat MEGA session/cache material as highly sensitive.
- Do not log passwords, session IDs, keys, tokens, or secret URLs.
- Isolate account-specific session/cache state.

Use a secret-management strategy suitable for deployment:

- Development: environment variables or local secret store.
- Production: managed secret store and/or encrypted secret database fields with application key management.

Encrypt sensitive provider credentials at rest.

Use:

- TLS in transit.
- Encryption at rest.
- Key rotation plan.
- Least-privilege service accounts.
- No secrets in Git.
- No secrets in frontend bundles.
- No secrets in logs.
- No secrets in error messages.

---

# 7. Database design

Use PostgreSQL.

Initial logical entities:

## users

```text
id
email
password_hash / identity_provider_id
display_name
status
created_at
updated_at
```

## cloud_accounts

```text
id
user_id
provider
display_name
provider_account_id
status
enabled
last_successful_check_at
last_sync_started_at
last_sync_completed_at
last_sync_error
created_at
updated_at
```

One user can have many cloud accounts.

Examples:

```text
User 101
  TeraBox - Personal
  TeraBox - Backup
  MEGA - Main
  MEGA - Archive
```

## cloud_credentials

Keep sensitive data separate.

Conceptually:

```text
id
cloud_account_id
credential_type
encrypted_access_token
encrypted_refresh_token
encrypted_session_data
expires_at
provider_metadata
created_at
updated_at
```

Do not store fields that do not apply to a provider.

Consider storing encrypted secret references instead of encrypted secret values if a managed secrets vault is used.

## folders

```text
id
cloud_account_id
provider_folder_id
parent_provider_folder_id
name
path_display
is_root
modified_at
created_at
updated_at
```

## files

```text
id
cloud_account_id
provider_file_id
parent_folder_id
name
path_display
mime_type
extension
size_bytes
checksum
media_type
is_folder
created_at
modified_at
deleted_at
last_seen_at
```

Do not assume provider IDs are globally unique.

Use a composite identity such as:

```text
(provider, cloud_account_id, provider_file_id)
```

## sync_jobs

```text
id
cloud_account_id
status
job_type
cursor
files_seen
folders_seen
started_at
finished_at
error
```

## download_jobs

```text
id
user_id
cloud_account_id
file_id
status
progress
bytes_total
bytes_completed
started_at
finished_at
error
```

## provider_events

Optional but useful for debugging/provider webhooks:

```text
id
provider
cloud_account_id
event_type
payload_reference
received_at
processed_at
status
```

---

# 8. File synchronization architecture

Do NOT fetch every provider's entire file tree on every page load.

Use background synchronization.

```text
Provider
   |
   v
Sync Worker
   |
   v
Normalize provider metadata
   |
   v
PostgreSQL
   |
   v
Unified file index
   |
   v
Fast API queries
   |
   v
Frontend
```

The UI should primarily query our database for:

- Folder listing.
- Search.
- Account filtering.
- Provider filtering.
- File metadata.
- Recent files.
- Favorites.
- Collections.

Actual file operations should go through the provider connector when needed.

---

# 9. Initial sync

After a successful account connection:

```text
Connected
   |
   v
Validate account
   |
   v
Create sync job
   |
   v
Background worker
   |
   v
Fetch folders/files
   |
   v
Normalize
   |
   v
Upsert metadata
   |
   v
Report progress
```

The user must NOT have to wait on a giant account scan before the dashboard becomes usable.

Example:

```text
TeraBox - Personal

Connection: Connected
Initial sync: Running

Files indexed: 18,420
Folders indexed: 1,220

████████████░░░░ 74%

You can browse already-indexed files.
```

Support incremental/resumable sync where the provider API allows it.

Store cursors/checkpoints where supported.

Avoid a design that requires a full re-index of a huge account every time.

---

# 10. Account status model

At minimum support:

```text
CONNECTING
SYNCING
CONNECTED
DEGRADED
REAUTH_REQUIRED
AUTH_FAILED
RATE_LIMITED
DISCONNECTED
DISABLED
ERROR
```

The UI should clearly explain the state.

Example:

```text
TeraBox - Personal
Connected
Last sync: 2 minutes ago
```

Or:

```text
MEGA - Archive
Action required
Your MEGA connection is no longer usable.

[Reconnect]
```

Do not expose raw provider error codes to users as the primary message.

Store the raw error internally for diagnostics.

---

# 11. Token lifecycle requirements

## TeraBox

Implement proactive token management.

Do not wait for every API call to fail.

Use:

```text
expires_at - safety_window
```

to determine when refresh should happen.

Recommended conceptual flow:

```text
API request
    |
    v
TokenManager
    |
    +---- token valid ------> use token
    |
    +---- token near expiry -> acquire refresh lock
                                  |
                                  v
                              re-check token
                                  |
                                  v
                             refresh once
                                  |
                                  v
                        atomically persist
                   access_token + refresh_token
                                  |
                                  v
                              use token
```

Important TeraBox constraint:

A refresh token is single-use.

Therefore:

- Lock refresh operations per cloud account.
- Never refresh blindly from multiple workers.
- Always persist the returned refresh token.
- Treat refresh as an atomic state transition.
- If a refresh fails because the token was already consumed, recover safely using the latest persisted state before declaring the connection broken.

If refresh token has expired or authorization has been revoked:

```text
REAUTH_REQUIRED
```

Then guide the user through the provider's authorization process again.

## MEGA

Do not invent token-refresh logic.

Research the exact official session lifecycle supported by the MEGA integration strategy chosen for this project.

Model MEGA credentials/session state behind the same `AuthManager` abstraction, but preserve provider-specific behavior internally.

---

# 12. Multi-account concurrency

The product MUST support:

```text
1 user
  |
  +-- TeraBox Account A
  +-- TeraBox Account B
  +-- MEGA Account A
  +-- MEGA Account B
```

Every provider operation must carry a specific:

```text
user_id
cloud_account_id
provider
provider_resource_id
```

Never rely on "current account" global state in the backend.

Avoid module-level/global provider sessions such as:

```python
current_mega_account = ...
```

That design will break when multiple users access the application concurrently.

All account-specific state must be scoped to the cloud-account identifier.

For MEGA in particular, carefully test how multiple sessions can be hosted safely and whether separate processes/containers or separate MEGAcmd instances are required.

---

# 13. Download architecture

Do not implement a naive "download entire file into Python memory" design.

For large media:

- Stream where the provider permits it.
- Support HTTP range requests where practical.
- Avoid loading multi-GB files into RAM.
- Use background download jobs for user-triggered persistent downloads.
- Track progress.
- Support retry where safe.
- Handle provider rate limits.
- Handle expired provider URLs/tokens.
- Cleanup temporary files.
- Enforce per-user and per-account concurrency limits.

Conceptual flow:

```text
User clicks Download
       |
       v
Create download_job
       |
       v
Queue
       |
       v
Worker
       |
       v
Provider connector
       |
       v
Provider file
       |
       +---- stream to user
       OR
       +---- temporary/object storage
```

Choose the exact download architecture after provider-specific testing.

Do not assume a direct-download URL can remain valid indefinitely.

---

# 14. Streaming/media architecture

The application should distinguish:

1. Metadata browsing.
2. Preview.
3. Streaming.
4. Download.

For media:

```text
User
  |
  v
Frontend player
  |
  v
Backend media endpoint
  |
  v
Provider connector
  |
  v
Provider
```

Where possible, prefer direct/authorized provider URLs or provider-supported streaming mechanisms to avoid making our backend the permanent bandwidth bottleneck.

If proxying is required:

- Support range requests.
- Do not buffer entire media files in memory.
- Implement cancellation.
- Enforce authorization on every media request.
- Prevent cross-account file access.
- Prevent users from guessing provider IDs and reading another user's files.

---

# 15. API design

Use REST initially.

Suggested endpoints:

## Authentication

```text
POST   /api/v1/auth/register
POST   /api/v1/auth/login
POST   /api/v1/auth/logout
GET    /api/v1/auth/me
```

## Cloud accounts

```text
GET    /api/v1/cloud-accounts
POST   /api/v1/cloud-accounts/{provider}/connect
GET    /api/v1/cloud-accounts/{provider}/callback
GET    /api/v1/cloud-accounts/{id}
PATCH  /api/v1/cloud-accounts/{id}
POST   /api/v1/cloud-accounts/{id}/test
POST   /api/v1/cloud-accounts/{id}/sync
POST   /api/v1/cloud-accounts/{id}/reconnect
DELETE /api/v1/cloud-accounts/{id}
```

## Files

```text
GET    /api/v1/files
GET    /api/v1/files/{id}
GET    /api/v1/files/{id}/children
GET    /api/v1/search
```

Support filters such as:

```text
account_id
provider
folder_id
media_type
extension
name
```

## File operations

```text
POST   /api/v1/files/{id}/download
GET    /api/v1/downloads/{id}
DELETE /api/v1/downloads/{id}

GET    /api/v1/files/{id}/stream
```

Only add mutation endpoints such as upload/move/delete after provider capability research and MVP validation.

---

# 16. Frontend UX

The frontend must be designed mobile-first.

Use:

- Next.js
- React
- TypeScript
- Responsive CSS
- Accessible components
- Touch-friendly controls

The desktop UI should not simply be a stretched mobile UI.

## Desktop navigation

Suggested:

```text
+---------------------------------------------------------+
| Logo | Search files...                 | Notifications   |
+--------------------+------------------------------------+
|                    |                                    |
| Dashboard          |  Files                             |
| Cloud Accounts     |                                    |
| All Files          |  Filters                           |
| Recent             |                                    |
| Favorites          |  File List                         |
| Downloads          |                                    |
| Settings           |                                    |
+--------------------+------------------------------------+
```

## Mobile navigation

Use:

- Bottom navigation.
- Compact top bar.
- Full-screen file browser.
- Bottom sheets for filters/actions.
- Sticky download/status controls.
- Touch-friendly list/grid toggles.

Suggested mobile tabs:

```text
Home
Files
Accounts
Downloads
Settings
```

---

# 17. Account connection UX

Example:

```text
Add Cloud Account

[TeraBox]
Connect TeraBox
This will open TeraBox's authorization flow.

[MEGA]
Connect MEGA
Use the supported MEGA connection method.
```

After connection:

```text
TeraBox - Personal

Connected
User: ********
Storage: ...
Last checked: just now

[Sync now]
[Disable]
[Remove]
```

Never ask a user to paste secrets into a generic textbox when an official authorization flow exists.

---

# 18. Provider/account filtering

This is a key product feature.

Example:

```text
Show files from:

[x] TeraBox - Personal
[x] TeraBox - Backup
[ ] MEGA - Archive
[x] MEGA - Main
```

The selected account IDs become part of the API query.

Example:

```text
GET /api/v1/files?account_ids=1,3,4
```

The backend must always enforce that those account IDs belong to the authenticated user.

Never trust account IDs sent by the client.

---

# 19. Search strategy

Start with PostgreSQL.

Search fields:

- name
- extension
- mime_type
- provider
- cloud account
- folder
- file size
- modified date
- media type

Do NOT introduce Elasticsearch/OpenSearch unless the project actually needs it.

When scale requires it:

```text
PostgreSQL -> source of truth
OpenSearch -> search index
```

Keep provider APIs out of interactive search paths whenever possible.

---

# 20. Background processing

Use a worker system.

Recommended starting stack:

```text
FastAPI
PostgreSQL
Redis
Celery
```

Jobs:

```text
sync_account
refresh_provider_token
test_account
download_file
cleanup_download
```

Workers should be idempotent.

A repeated sync job must not corrupt metadata.

A repeated callback should not create duplicate cloud accounts.

---

# 21. Observability

Every important operation needs:

- structured logs
- request ID
- user ID
- cloud account ID
- provider
- job ID
- duration
- status
- error category

Never log secrets.

Example:

```json
{
  "event": "provider_sync_completed",
  "provider": "terabox",
  "cloud_account_id": 42,
  "files_seen": 19232,
  "duration_ms": 1830,
  "status": "success"
}
```

Metrics:

```text
provider_api_latency
provider_api_errors
token_refresh_success
token_refresh_failure
sync_duration
sync_files_processed
download_throughput
download_failures
active_downloads
```

---

# 22. Rate limits and resilience

Every connector must have:

- timeout
- retry policy
- exponential backoff where appropriate
- provider-specific error mapping
- rate-limit handling
- circuit breaker or temporary backoff for repeated provider failure

Do not blindly retry:

- invalid credentials
- revoked authorization
- deleted files
- permission errors
- malformed requests

Retry transient problems, not permanent problems.

---

# 23. Security model

Threat model for this application:

1. Credential theft.
2. Cross-user data access.
3. Token leakage.
4. Provider-account takeover through stolen session material.
5. SSRF through provider URLs.
6. Malicious file names/content.
7. Download abuse.
8. API enumeration.
9. Broken authorization.
10. Excessive provider usage.
11. Path traversal in downloaded files.
12. Malicious uploads if upload is later supported.

Requirements:

- User authorization checks on every cloud-account operation.
- User ownership checks on every file operation.
- Never expose provider secrets to clients.
- Validate provider URLs before server-side fetching.
- Avoid arbitrary server-side URL fetch endpoints.
- Sanitize/display filenames safely.
- Virus/malware scanning strategy if uploads are introduced.
- Per-user rate limiting.
- Per-account rate limiting.
- Audit trail for sensitive actions.
- Secret rotation.
- Secure logout/disconnect.
- Account deletion workflow.

---

# 24. Mobile application strategy

The first release can be a responsive web application.

However, architecture should remain compatible with a future mobile app.

Recommended future mobile stack:

```text
React Native + Expo
```

or, if deep native SDK integration for MEGA proves necessary:

```text
React Native
+
native modules for provider-specific SDKs
```

Do not put provider credentials in mobile source code.

The mobile app should communicate with our backend for cloud-account management.

Only use direct provider access from mobile when there is a concrete security and product reason.

Prefer:

```text
Mobile App
    |
    v
Our API
    |
    v
Provider connector
```

rather than:

```text
Mobile App
    |
    +--> TeraBox
    +--> MEGA
    +--> ...
```

That keeps authorization rules centralized.

---

# 25. Technology stack recommendation

## Frontend

```text
Next.js
React
TypeScript
Tailwind CSS
TanStack Query
```

Use a component library if it accelerates accessible, responsive UI, but do not lock the system into a huge UI framework unnecessarily.

## Backend

```text
Python
FastAPI
Pydantic
SQLAlchemy
Alembic
```

## Database

```text
PostgreSQL
```

## Jobs/cache

```text
Redis
Celery
```

## File object storage

Do not add initially.

Add later only for:

- temporary downloads
- transcoding
- thumbnails
- caching
- provider-to-provider transfer
- offline processing

If needed later:

```text
S3
Cloudflare R2
Azure Blob
GCS
```

## MEGA integration

Prefer:

```text
MEGA SDK
```

or:

```text
MEGAcmd isolated adapter
```

after proof-of-concept testing.

Do not introduce an unofficial scraping library when official SDK/tooling is available.

## Deployment

Start with:

```text
Docker Compose
```

for development.

Production can later use:

```text
Managed PostgreSQL
Managed Redis
Container platform
Secret manager
Object storage if required
Monitoring
```

Do not start with Kubernetes unless scale actually requires it.

---

# 26. Project structure

Use a clean monorepo:

```text
unified-cloud-manager/
│
├── apps/
│   ├── web/
│   │   ├── app/
│   │   ├── components/
│   │   ├── features/
│   │   ├── hooks/
│   │   ├── lib/
│   │   └── tests/
│   │
│   └── mobile/
│       └── (future React Native / Expo app)
│
├── services/
│   └── api/
│       ├── app/
│       │   ├── api/
│       │   ├── core/
│       │   ├── db/
│       │   ├── models/
│       │   ├── schemas/
│       │   ├── services/
│       │   ├── providers/
│       │   │   ├── base/
│       │   │   ├── terabox/
│       │   │   └── mega/
│       │   ├── workers/
│       │   └── main.py
│       └── tests/
│
├── docs/
│   ├── architecture/
│   ├── providers/
│   ├── api/
│   ├── security/
│   └── adr/
│
├── infra/
│   ├── docker/
│   ├── compose/
│   └── deployment/
│
├── scripts/
├── .env.example
├── docker-compose.yml
├── README.md
└── INSTRUCTIONS.md
```

---

# 27. ADRs

Create Architecture Decision Records for important decisions.

At minimum:

```text
ADR-001 Provider abstraction
ADR-002 PostgreSQL as metadata store
ADR-003 Redis + Celery for background jobs
ADR-004 TeraBox OAuth/token strategy
ADR-005 MEGA integration strategy
ADR-006 Provider credential storage strategy
ADR-007 Download/streaming architecture
ADR-008 Responsive web + future mobile architecture
```

Each ADR should explain:

- problem
- options
- chosen solution
- reason
- consequences
- alternatives rejected

---

# 28. Testing requirements

## Unit tests

Test:

- provider abstraction
- token management
- token expiry logic
- TeraBox signature generation
- TeraBox refresh logic
- single-use refresh token race prevention
- file normalization
- file ID mapping
- ownership authorization
- filtering
- search
- job state transitions
- retry logic

## Integration tests

At minimum:

```text
Connect TeraBox
   ↓
callback
   ↓
token exchange
   ↓
account validation
   ↓
list files
   ↓
sync metadata
```

For MEGA:

```text
Create isolated test account
   ↓
authenticate
   ↓
list nodes
   ↓
download test file
   ↓
stream test file
   ↓
logout
```

Use dedicated test accounts. Never use real personal production cloud credentials in automated tests.

## End-to-end tests

Use Playwright for web.

Test:

```text
Register
Login
Add TeraBox
Connection success
Files appear
Filter by account
Search
Open folder
Download
Disconnect account
Reconnect
```

Mobile later:

- Android emulator
- iOS simulator
- real-device smoke tests

---

# 29. Performance requirements

Target responsive UI behavior:

- Local UI interactions should feel immediate.
- File browsing should primarily hit indexed metadata.
- Avoid provider network round-trips for every UI action.
- Use pagination/infinite scrolling.
- Avoid loading thousands of file records at once.
- Debounce search.
- Cache stable API results appropriately.
- Use background synchronization.
- Use async I/O where appropriate.
- Stream large files rather than buffering them.

Measure, do not guess.

Before optimizing, establish benchmarks for:

```text
100 files
10,000 files
100,000 files
1,000,000 metadata records
multiple connected accounts
multiple simultaneous sync jobs
multiple simultaneous downloads
```

---

# 30. UX performance states

Never leave the user staring at a spinner with no explanation.

Use states:

```text
Loading
Refreshing
Syncing
Downloading
Paused
Completed
Retrying
Rate limited
Authentication required
Provider unavailable
```

Show actionable information.

Bad:

```text
Error
```

Better:

```text
TeraBox could not be refreshed.
Your authorization may have expired.

[Reconnect]
```

---

# 31. Implementation phases

Do not implement everything at once.

## Phase 0 — Discovery and research

Deliver:

- repository assessment
- architecture proposal
- official provider documentation review
- provider capability matrix
- MEGA integration spike plan
- TeraBox integration plan
- security threat model
- database ERD
- API specification draft
- frontend UX wireframes
- ADR list

Stop and review the plan before large implementation changes.

## Phase 1 — Project foundation

Build:

- monorepo
- Docker Compose
- FastAPI
- PostgreSQL
- Redis
- Celery
- Next.js
- migrations
- basic auth
- CI
- linting
- formatting
- test framework
- environment configuration

## Phase 2 — TeraBox connector

Implement only the essential operations:

1. connect
2. callback
3. token exchange
4. token storage
5. token refresh
6. account info
7. folder listing
8. file listing
9. metadata normalization
10. initial sync

Do not move to advanced media features until this is stable.

## Phase 3 — TeraBox unified file browser

Implement:

- account list
- sync status
- file browser
- account filters
- search
- file details
- basic download
- error states

## Phase 4 — MEGA proof of concept

Before integrating into the main product:

- prove SDK/MEGAcmd deployment
- prove authentication/session persistence
- prove one account
- prove multiple accounts
- prove isolation
- prove listing
- prove download
- prove streaming
- document operational constraints

Only then integrate with the generic provider layer.

## Phase 5 — MEGA connector

Implement:

- connection
- session management
- account info
- node/folder listing
- file listing
- sync
- download
- streaming where supported
- disconnect

## Phase 6 — Unified experience

Enable:

- cross-provider search
- account selection
- provider filters
- recent files
- favorites
- combined media view
- downloads manager

## Phase 7 — Mobile

Build responsive web first.

Then implement a React Native/Expo client using the same backend API.

## Phase 8 — Advanced capabilities

Only after core reliability:

- upload
- rename
- move
- delete
- bulk download
- provider-to-provider copy
- deduplication
- thumbnails
- collections
- scheduled sync
- backup policies

---

# 32. Explicit MVP scope

The MVP is complete only when all of this works:

### Authentication

- User can register/login.
- User cannot access another user's data.

### TeraBox

- User can connect TeraBox through the supported authorization mechanism.
- Connection status is shown.
- Token refresh works automatically.
- Refresh-token race condition is handled.
- Reauthorization is shown when required.
- User can see account information.
- User can browse files.
- Background synchronization works.
- User can search files.
- User can download a supported test file.

### MEGA

- Integration strategy is proven using official SDK/tooling.
- One MEGA account can be connected safely.
- Session state is isolated.
- Multiple MEGA accounts are tested.
- Files can be listed.
- File metadata can be indexed.
- Download is supported.
- Streaming behavior is documented and tested.

### UI

- Desktop responsive UI.
- Mobile responsive UI.
- Account selection.
- Provider filtering.
- Loading states.
- Error states.
- Connection health.
- Sync progress.
- Download progress.

---

# 33. What NOT to do

Do NOT:

- scrape cloud-provider websites unless there is an explicitly approved, compliant reason and no supported API/SDK path.
- store provider passwords in plaintext.
- expose provider secrets to frontend/mobile code.
- copy all files to our servers by default.
- load entire large files into Python memory.
- use a global "current cloud account".
- assume all providers use OAuth.
- assume all providers have identical capabilities.
- assume unlimited provider authorization.
- assume a refresh token can always be reused.
- hard-code provider-specific logic throughout the core services.
- make every page load call every provider.
- introduce Kubernetes prematurely.
- introduce Elasticsearch prematurely.
- build upload/delete/move before basic listing/download is stable.
- fake provider functionality in production code.
- hide provider limitations from users.

---

# 34. Research discipline

For every provider:

1. Find the official developer documentation.
2. Record authentication model.
3. Record token/session lifetime.
4. Record refresh behavior.
5. Record file-list APIs.
6. Record pagination/cursor behavior.
7. Record download behavior.
8. Record streaming/range behavior.
9. Record upload support.
10. Record delete/move/rename support.
11. Record rate limits.
12. Record error codes.
13. Record regional/domain requirements.
14. Record SDK/platform constraints.
15. Record provider terms/usage restrictions relevant to the product.

Use official documentation as the primary source.

If official documentation is unclear, explicitly mark the item:

```text
UNKNOWN — REQUIRES PROOF-OF-CONCEPT
```

Do not invent behavior.

---

# 35. Provider capability matrix

Create and maintain a document like:

| Capability | TeraBox | MEGA |
|---|---|---|
| Authentication | Verify official flow | SDK/session |
| Account info | Required | Required |
| List folders | Required | Required |
| List files | Required | Required |
| Search | Verify | Verify |
| Download | Verify | Verify |
| Streaming | Verify | Verify |
| Range requests | Verify | Verify |
| Upload | Later | Later |
| Rename | Later | Later |
| Move | Later | Later |
| Delete | Later | Later |
| Token refresh | Supported | Provider-specific |
| Multi-account | Required | Must prove |
| Web | Required | Required |
| Mobile | Backend-driven | Backend-driven |

Do not mark a feature "supported" just because the provider website supports it manually. Confirm that it is available through the integration mechanism we are using.

---

# 36. Deliverables expected from the agent

Before coding:

```text
docs/
├── architecture-overview.md
├── provider-capability-matrix.md
├── terabox-integration.md
├── mega-integration.md
├── security-model.md
├── data-model.md
├── api-spec.md
├── sync-design.md
├── download-stream-design.md
└── adr/
```

Also produce:

- ER diagram.
- Architecture diagram.
- Sequence diagram for TeraBox connection.
- Sequence diagram for TeraBox token refresh.
- Sequence diagram for file sync.
- Sequence diagram for download.
- Sequence diagram for MEGA connection.
- Mobile UX wireframe description.
- Deployment architecture.

---

# 37. Required sequence diagrams

## TeraBox connect

```text
User -> Frontend: Click Connect TeraBox
Frontend -> Backend: Create authorization request
Backend -> Frontend: Authorization URL
Frontend -> TeraBox: Authorization
TeraBox -> Backend: callback(code)
Backend -> TeraBox: exchange code
TeraBox -> Backend: access_token + refresh_token
Backend -> DB/Vault: store encrypted credentials
Backend -> TeraBox: token/account validation
Backend -> Queue: enqueue initial sync
Backend -> Frontend: Connected
```

## TeraBox refresh

```text
Request
  |
  v
TokenManager
  |
  +--> token valid --> API
  |
  +--> token expiring
          |
          v
       acquire lock
          |
          v
       re-check
          |
          v
       refresh token
          |
          v
       save NEW pair
          |
          v
       API request
```

## File sync

```text
Scheduler / user
      |
      v
Queue
      |
      v
Sync Worker
      |
      v
Provider Connector
      |
      v
Provider API/SDK
      |
      v
Normalize metadata
      |
      v
PostgreSQL upsert
      |
      v
Progress event
      |
      v
Frontend
```

## File download

```text
User
 |
 v
Frontend
 |
 v
Backend authorization
 |
 v
Database lookup
 |
 v
Provider connector
 |
 v
Provider
 |
 v
Stream / download path
 |
 v
User
```

---

# 38. Error handling principles

Map provider-specific errors into internal categories:

```text
AUTH_REQUIRED
AUTH_EXPIRED
AUTH_REVOKED
NOT_FOUND
PERMISSION_DENIED
RATE_LIMITED
PROVIDER_UNAVAILABLE
NETWORK_ERROR
INVALID_REQUEST
FILE_UNAVAILABLE
UNSUPPORTED_OPERATION
UNKNOWN_PROVIDER_ERROR
```

Internal logs should retain:

- provider
- provider error code
- provider request ID
- HTTP status
- internal job ID

User-facing messages should be safe and understandable.

---

# 39. Code quality requirements

Use:

- strict typing
- clear interfaces
- small services
- dependency injection
- repository pattern where useful
- structured exceptions
- migrations
- configuration validation
- unit tests
- integration tests
- linting
- formatting
- pre-commit hooks
- CI

Avoid:

- giant service classes
- provider logic inside route handlers
- database queries scattered through frontend logic
- global mutable state
- magic constants
- raw provider API calls from business services
- duplicated token handling

---

# 40. Implementation rule for the agent

When you start implementation:

### First response

Show:

1. current repository assessment
2. researched provider facts
3. architecture
4. implementation phases
5. risks
6. recommended MVP
7. files you intend to create/change

### Then implement Phase 1.

After each major phase:

- run tests
- show test results
- identify known limitations
- update documentation

Do not claim a provider integration works until it has been exercised against the real provider or a clearly identified official test/sandbox environment.

---

# 41. Success criteria

The project should ultimately feel to the user like:

```text
                 MY CLOUD

   ┌───────────────────────────────────┐
   │ Connected Accounts                │
   │                                   │
   │ ☑ TeraBox - Personal              │
   │ ☑ TeraBox - Backup                │
   │ ☑ MEGA - Main                     │
   │ ☐ MEGA - Archive                  │
   └───────────────────────────────────┘

   Search: "movie.mp4"

   ┌───────────────────────────────────┐
   │ movie.mp4                         │
   │ TeraBox - Personal                │
   │ 2.4 GB                            │
   │ [Preview] [Download]              │
   ├───────────────────────────────────┤
   │ movie.mp4                         │
   │ MEGA - Main                       │
   │ 2.4 GB                            │
   │ [Preview] [Download]              │
   └───────────────────────────────────┘
```

The user's mental model should be:

> "I connected my cloud accounts once, and now I can manage my files from one place."

The system's mental model should be:

> "Each provider is an independent connector, our database is the metadata/index layer, and the provider remains the source of truth for the actual file content."

---

# 42. Official research sources

Primary sources used for the initial architecture research:

- TeraBox Open Platform documentation — authentication, authorization code flow, token exchange, token refresh, API-domain discovery, and provider APIs.
- MEGA SDK official GitHub repository — SDK architecture, supported client examples, C++ API, and platform support.
- MEGAcmd official GitHub repository and User Guide — session behavior, scripting, login/logout, WebDAV, streaming, and operational model.

These sources must be re-checked before implementation because provider APIs and policies can change.

---

# 43. Final instruction to the agent

Build this as a **real product**, not a demo.

Prioritize:

1. Correct provider integration.
2. Security.
3. Multi-account isolation.
4. Reliable token/session lifecycle.
5. Fast metadata browsing.
6. Background synchronization.
7. Large-file handling.
8. Responsive desktop/mobile UX.
9. Maintainable provider abstraction.
10. Clear observability and testing.

Start with research and architecture.

Then implement:

```text
TeraBox connection
        ↓
TeraBox token lifecycle
        ↓
TeraBox account validation
        ↓
TeraBox metadata sync
        ↓
Unified file browser
        ↓
TeraBox download
        ↓
MEGA proof of concept
        ↓
MEGA connector
        ↓
Unified multi-provider experience
```

Do not skip the provider proof-of-concept stage, especially for MEGA.


---

# 44. Provider Connection Reference — Credentials, Authorization, and Connection Flow

This page is the implementation reference for **what the user supplies, what our application owns, what the provider owns, and how an account becomes connected**.

The core rule is:

> Never design a generic "cloud username + cloud password" connection form. Each provider has its own official authentication mechanism.

---

## 44.1 TeraBox — what credentials are required?

There are two different categories of credentials.

### A. Application-level credentials

These belong to **our application**, not the end user.

TeraBox's current Open Platform documentation says an integration application needs:

```text
client_id
client_secret
private_secret
```

These are obtained by applying for a TeraBox integration application.

The `private_secret` is used in the documented dynamic signature calculation.

These values are:

```text
SERVER-ONLY SECRETS
```

They must never be sent to:

- browser JavaScript
- React Native bundle
- mobile application source
- public API responses
- Git repository
- client-side environment variables

The current TeraBox documentation describes the authorization-code flow and server-side token exchange. It also documents a device-code/QR-code flow.

Official source:
TeraBox Open Platform documentation:
https://www.terabox.com/integrations/docs?lang=en

---

### B. End-user authorization

The user should NOT normally type their TeraBox password into our application.

Instead:

```text
Our App
   |
   | "Connect TeraBox"
   v
TeraBox authorization page
   |
   | User logs into TeraBox
   | User grants authorization
   v
TeraBox
   |
   | authorization code
   v
Our Backend
   |
   | client_id
   | client_secret
   | private_secret/signature
   | authorization code
   v
TeraBox token endpoint
   |
   +--> access_token
   +--> refresh_token
```

The current TeraBox documentation states:

```text
authorization code
       ↓
access_token
       +
refresh_token
```

The access token currently expires after 2 days and the refresh token after 30 days.

Each refresh token is single-use and the refresh operation returns a replacement refresh token.

Therefore the backend must persist the newest refresh token after every successful refresh.

---

## 44.2 TeraBox connection sequence

```text
USER
 |
 | Click "Connect TeraBox"
 v
FRONTEND
 |
 | POST /api/v1/cloud-accounts/terabox/connect
 v
BACKEND
 |
 | Create authorization request
 v
FRONTEND
 |
 | Open official TeraBox authorization page
 v
TERABOX
 |
 | User authenticates
 | User authorizes our application
 v
TERABOX
 |
 | Redirect/callback with `code`
 v
BACKEND CALLBACK
 |
 | Validate state
 | Validate callback
 |
 | Exchange code
 v
TERABOX TOKEN API
 |
 | access_token
 | refresh_token
 v
BACKEND
 |
 | Store encrypted credential material
 | Get token information
 | Get provider API domain
 | Validate account
 |
 | Create cloud_account
 |
 | Enqueue initial sync
 v
DATABASE + QUEUE
 |
 v
FRONTEND
 |
 | "TeraBox connected"
 v
CONNECTED
```

---

## 44.3 TeraBox token lifecycle

Current documented behavior:

```text
access_token
    |
    +---- valid for approximately 2 days
    |
    +---- refresh before expiry
               |
               v
        refresh_token
               |
               +---- valid for approximately 30 days
               |
               +---- single use
               |
               v
        new access_token
        new refresh_token
```

Important:

```text
OLD refresh_token
       |
       X
cannot be reused after successful refresh
```

Therefore:

```text
refresh operation
      |
      v
lock cloud_account
      |
      v
read latest credentials
      |
      v
refresh
      |
      v
write new access_token + new refresh_token atomically
      |
      v
unlock
```

If the refresh token expires or authorization is revoked:

```text
CONNECTED
    |
    v
REAUTH_REQUIRED
    |
    v
User clicks "Reconnect"
```

Do not promise permanent authorization.

---

# 45. MEGA — what credentials are required?

MEGA must be handled differently from TeraBox.

Do NOT assume a TeraBox-style OAuth flow.

The official MEGA tooling exposes a client/session model.

The initial connection may require:

```text
MEGA account email
MEGA account password
```

depending on the official SDK/MEGAcmd integration path selected during implementation.

The password is used to establish the authenticated MEGA session.

After successful authentication, the application should use the authenticated session rather than repeatedly asking for the user's password.

The MEGA session/cache material must be treated as highly sensitive.

---

## 45.1 MEGA credential categories

### A. End-user credentials

Potential initial login information:

```text
email
password
```

Do not permanently store the raw password by default.

The implementation must first verify the exact official SDK/session behavior.

### B. Session credential

After authentication:

```text
MEGA session
```

The session is effectively a credential.

Treat it as secret.

Do not:

- log it
- return it to frontend
- expose it in browser storage
- commit it to Git
- place it in analytics events
- include it in exception messages

Store it using the application's secure credential-storage mechanism.

---

# 46. MEGA connection flow

The intended backend architecture is:

```text
USER
 |
 | Click "Connect MEGA"
 v
FRONTEND
 |
 | Secure connection request
 v
BACKEND
 |
 | MEGA authentication adapter
 v
MEGA SDK / MEGAcmd
 |
 | authenticate
 v
MEGA
 |
 | authenticated session
 v
BACKEND
 |
 | securely persist session state
 | validate account
 | retrieve account metadata
 | create cloud_account
 |
 | enqueue initial sync
 v
QUEUE
 |
 v
DATABASE
 |
 v
FRONTEND
 |
 | "MEGA connected"
 v
CONNECTED
```

The exact implementation must be selected after an official-tool proof of concept.

---

# 47. MEGA session isolation

This is a critical requirement.

The product may contain:

```text
User A
  |
  +-- MEGA Account 1
  +-- MEGA Account 2

User B
  |
  +-- MEGA Account 3
```

Never implement this using one global MEGA session.

Bad architecture:

```text
global mega_session
```

because one user's account could accidentally become another user's active session.

Instead use:

```text
cloud_account_id
       |
       v
MEGA session context
```

Conceptually:

```text
MEGA Account 1
    |
    +--> session_1

MEGA Account 2
    |
    +--> session_2

MEGA Account 3
    |
    +--> session_3
```

The agent MUST perform a proof-of-concept to determine whether these sessions require:

- separate SDK client instances,
- separate MEGAcmd processes,
- separate working directories/cache locations,
- separate containers,
- or another official supported isolation strategy.

Do not guess.

---

# 48. User-facing connection page

The frontend should have one dedicated page:

```text
Connect Cloud Storage
```

Example:

```text
+--------------------------------------------------+
|              Connect Cloud Storage               |
|                                                  |
| Connect your cloud accounts and access files     |
| from one place.                                  |
|                                                  |
|  ┌────────────────────────────────────────────┐  |
|  │ TeraBox                                    │  |
|  │ Official authorization                     │  |
|  │                                            │  |
|  │             [ Connect TeraBox ]            │  |
|  └────────────────────────────────────────────┘  |
|                                                  |
|  ┌────────────────────────────────────────────┐  |
|  │ MEGA                                       │  |
|  │ Secure MEGA account connection              │  |
|  │                                            │  |
|  │               [ Connect MEGA ]             │  |
|  └────────────────────────────────────────────┘  |
|                                                  |
+--------------------------------------------------+
```

Do not present a generic form like:

```text
Provider: ______
Username: ______
Password: ______
```

That is insecure and cannot correctly represent provider-specific authentication.

---

# 49. TeraBox user experience

Recommended flow:

```text
Connect TeraBox
       |
       v
"Continue to TeraBox"
       |
       v
Official TeraBox authorization
       |
       v
User authorizes
       |
       v
Return to application
       |
       v
"Connecting..."
       |
       v
"Connected"
       |
       v
Initial sync
```

The user should see:

```text
TeraBox - Personal

Status       Connected
Account      ********
Last sync    2 minutes ago
Files        24,281
Folders      1,821

[Browse files]
[Sync now]
[Disconnect]
```

---

# 50. MEGA user experience

Recommended initial UX:

```text
Connect MEGA

MEGA email
[____________________________]

MEGA password
[____________________________]

[ Connect securely ]
```

If the final official SDK flow supports a better authorization mechanism, replace this UX with that mechanism.

After login:

```text
MEGA - Main

Status       Connected
Account      user@example.com
Last sync    just now
Files        8,421

[Browse files]
[Sync now]
[Disconnect]
```

The raw password must not be shown again after the initial connection.

---

# 51. Credentials ownership matrix

Maintain this matrix in the implementation:

| Credential / Secret | Owned by | Stored where | Frontend access |
|---|---|---|---|
| TeraBox `client_id` | Our application | server config | No |
| TeraBox `client_secret` | Our application | secret manager | No |
| TeraBox `private_secret` | Our application | secret manager | No |
| TeraBox authorization `code` | Provider/user flow | transient backend | No |
| TeraBox `access_token` | Provider authorization | encrypted credential store | No |
| TeraBox `refresh_token` | Provider authorization | encrypted credential store | No |
| MEGA email | User | account metadata | Limited/display only |
| MEGA password | User | transient login handling | Never persist by default |
| MEGA session | Provider session | encrypted credential/session store | No |
| Provider API URLs | Provider | metadata/cache | No secret |

The exact MEGA session representation must be confirmed through the chosen official integration mechanism.

---

# 52. Connection-state machine

All providers should expose a normalized state model:

```text
                    +-------------+
                    | DISCONNECTED|
                    +------+------+
                           |
                           | connect
                           v
                    +-------------+
                    | CONNECTING  |
                    +------+------+
                           |
                     success
                           |
                           v
                    +-------------+
                    | CONNECTED   |
                    +------+------+
                           |
             +-------------+-------------+
             |                           |
       auth problem                 provider error
             |                           |
             v                           v
   +------------------+          +---------------+
   | REAUTH_REQUIRED  |          |    DEGRADED   |
   +--------+---------+          +-------+-------+
            |                            |
            | reconnect                  | recovery
            v                            v
        CONNECTING                   CONNECTED
```

This state machine should be provider-independent.

---

# 53. Recommended technology stack for this product

The recommended initial stack is:

## Frontend

```text
Next.js
React
TypeScript
Tailwind CSS
TanStack Query
```

Why:

- responsive web
- desktop + mobile browser support
- strong TypeScript ecosystem
- server/client rendering options
- reusable component architecture
- easy future transition to a shared React mental model for React Native

## Backend

```text
Python
FastAPI
Pydantic
SQLAlchemy
Alembic
```

Why:

- strong API development
- excellent async support
- type validation
- easy provider-service abstraction
- good fit for background/data-processing workloads
- straightforward testing

## Database

```text
PostgreSQL
```

Use it as the source of truth for:

- users
- connected accounts
- metadata
- sync state
- job state
- application settings

## Queue / cache

```text
Redis
Celery
```

Use for:

- initial sync
- incremental sync
- token refresh jobs
- download jobs
- cleanup
- retry handling

## MEGA integration

Start with:

```text
Official MEGA SDK
```

and evaluate:

```text
MEGA SDK
vs
MEGAcmd adapter
```

during the proof-of-concept.

Do not select a third-party unofficial MEGA wrapper without documenting why the official SDK/tooling cannot meet the requirement.

## Infrastructure

Development:

```text
Docker Compose
```

Production:

```text
Docker containers
Managed PostgreSQL
Managed Redis
Secret manager
Observability
```

Add Kubernetes only if scale and operational requirements justify it.

## Optional later components

Only add these when measurements justify them:

```text
S3 / R2 / Blob Storage
OpenSearch
CDN
Object-storage cache
Transcoding workers
Thumbnail service
```

---

# 54. Recommended final architecture

```text
                    WEB / MOBILE
                         |
                         v
                  +-------------+
                  |   Next.js   |
                  | React / TS  |
                  +------+------+
                         |
                       HTTPS
                         |
                         v
                  +-------------+
                  |   FastAPI   |
                  +------+------+
                         |
       +-----------------+-----------------+
       |                 |                 |
       v                 v                 v
 Account Service    File Service     Download Service
       |                 |                 |
       +-----------------+-----------------+
                         |
                  Provider Layer
                         |
              +----------+----------+
              |                     |
              v                     v
       TeraBoxProvider        MegaProvider
              |                     |
              v                     v
       TeraBox Open API       MEGA SDK/MEGAcmd
              |                     |
              v                     v
          TeraBox                  MEGA


                  +-------------+
                  | PostgreSQL  |
                  +-------------+

                  +-------------+
                  |    Redis    |
                  +-------------+

                  +-------------+
                  |   Celery    |
                  |   Workers   |
                  +-------------+

                  +-------------+
                  |   Secrets   |
                  |    Store    |
                  +-------------+
```

The most important architectural principle is:

```text
UI
 |
 v
Application API
 |
 v
Provider abstraction
 |
 +---- TeraBox
 |
 +---- MEGA
 |
 +---- Future provider
```

The application should never need to know the provider-specific authentication details when performing generic operations such as:

```text
list files
search
download
stream
sync
check connection
```

Those details belong inside the provider connector.

---

# 55. Official-source verification requirement

Before implementation, the agent MUST re-check the official provider documentation.

TeraBox official documentation currently confirms:

- `client_id`
- `client_secret`
- `private_secret`
- authorization-code flow
- device-code flow
- `access_token`
- `refresh_token`
- 2-day access-token validity
- 30-day refresh-token validity
- single-use refresh tokens
- provider-specific API-domain discovery

Source:
https://www.terabox.com/integrations/docs?lang=en

For MEGA, verify the current official SDK and MEGAcmd documentation before finalizing the credential/session implementation.

If the current provider documentation differs from this document, **the current official documentation wins**, and the agent must update this document and the relevant ADR before implementing the changed behavior.

