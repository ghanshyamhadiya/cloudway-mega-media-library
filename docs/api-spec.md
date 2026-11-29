# REST API specification draft

Base: `/api/v1`. JSON uses UTF-8, ISO-8601 UTC timestamps and opaque UUIDs. Web auth uses a Secure HttpOnly SameSite cookie plus CSRF protection on state-changing requests. All resources are filtered by the authenticated owner; supplied account IDs are never trusted.

## Conventions

Success list envelope: `{ "items": [], "next_cursor": null }`. Use opaque keyset cursors and bounded `limit` (default 50, max 200). Error envelope:

```json
{"error":{"code":"AUTH_REQUIRED","message":"Reconnect this cloud account.","request_id":"...","details":{}}}
```

Provider raw codes/secrets never appear in responses. Typical status mapping: 400 invalid, 401 unauthenticated, 403 unauthorized, 404 absent-or-not-owned, 409 state/idempotency conflict, 416 invalid range, 422 validation, 429 limited, 502/503 provider failure. Accept `Idempotency-Key` on connect completion, sync, and download creation.

## Authentication

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/register` | Create application user |
| POST | `/auth/login` | Establish/rotate application session |
| POST | `/auth/logout` | Revoke session |
| GET | `/auth/me` | Current user and preferences |

Passwords never appear in logs or responses.

## Cloud accounts

| Method | Path | Notes |
|---|---|---|
| GET | `/cloud-accounts` | Owned account summaries, health, capabilities, sync counts |
| POST | `/cloud-accounts/{provider}/connect` | Begin provider-specific flow; TeraBox returns authorization URL; MEGA shape remains POC-dependent |
| GET | `/cloud-accounts/terabox/callback` | Provider callback; validate one-use state; browser redirect to safe app result |
| POST | `/cloud-accounts/mega/complete` | Provisional route only if selected official path needs credentials; POC may replace it |
| GET | `/cloud-accounts/{id}` | Owned account details |
| PATCH | `/cloud-accounts/{id}` | Friendly name and enabled state only |
| POST | `/cloud-accounts/{id}/test` | Async health check; `202` job reference |
| POST | `/cloud-accounts/{id}/sync` | Idempotent async sync; `202` |
| POST | `/cloud-accounts/{id}/reconnect` | Begin provider-specific reconnection |
| DELETE | `/cloud-accounts/{id}` | Revoke/logout if possible, purge credentials, cancel jobs; `202` if async |

Example account response:

```json
{"id":"...","provider":"terabox","display_name":"Personal","status":"SYNCING","enabled":true,"capabilities":{"list":false,"download":false,"stream":false},"last_sync_completed_at":null,"sync":{"files_seen":18420,"folders_seen":1220}}
```

Capabilities default false until verified and implemented.

## Files and search

| Method | Path | Query |
|---|---|---|
| GET | `/files` | `account_ids` repeated, `provider`, `folder_id`, `media_type`, `extension`, `name`, `modified_after/before`, `cursor`, `limit`, `sort` |
| GET | `/files/{id}` | Metadata and capability-filtered actions |
| GET | `/files/{id}/children` | Folder children with cursor |
| GET | `/search` | Required `q`; same filters and cursor |

Interactive reads use indexed metadata and include `indexed_at`/account freshness. Unknown/non-owned account IDs produce non-enumerating 404/403 policy; every selected ID is ownership-joined in the query.

## Download and stream

| Method | Path | Behavior |
|---|---|---|
| POST | `/files/{id}/download` | Create authorized job or short-lived delivery plan; `202` with job |
| GET | `/downloads/{id}` | Owned progress/status |
| DELETE | `/downloads/{id}` | Cancel and schedule cleanup |
| GET/HEAD | `/files/{id}/stream` | Authorized media proxy/redirect only when capability proven; supports validated single range if provider path does |

Do not expose permanent provider URLs. Stream response defines `Accept-Ranges` only when end-to-end support is proven; preserve safe `Content-Type`, `Content-Length`, `Content-Range`, `ETag` where valid, `Content-Disposition`, `nosniff`, and private cache policy.

## Jobs/status delivery

MVP may poll job/account resources with ETag/conditional requests. A later authenticated SSE endpoint may provide progress; PostgreSQL remains authoritative and events are hints. Job states include queued/running/retrying/paused/completed/failed/cancelled.

## Error categories

`AUTH_REQUIRED`, `AUTH_EXPIRED`, `AUTH_REVOKED`, `NOT_FOUND`, `PERMISSION_DENIED`, `RATE_LIMITED`, `PROVIDER_UNAVAILABLE`, `NETWORK_ERROR`, `INVALID_REQUEST`, `FILE_UNAVAILABLE`, `UNSUPPORTED_OPERATION`, `UNKNOWN_PROVIDER_ERROR`.

Mutation APIs (upload, rename, move, delete) are deliberately absent from MVP pending provider verification.
