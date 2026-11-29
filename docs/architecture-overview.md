# Architecture overview

Status: Phase 0 proposal; no provider connector has been implemented or proven.

## Repository assessment

At assessment time the greenfield repository contains only `INSTRUCTIONS.md`; there is no application, infrastructure, test, CI, or existing stack to preserve. Phase 0 creates documentation only. The proposed Phase 1 is therefore a clean monorepo foundation rather than a migration.

## Goals and boundaries

The product is a multi-user, multi-account metadata index and file-access gateway. Providers remain authoritative for file bytes; the application stores normalized metadata, credentials/session references, and job state. All operations are scoped by authenticated `user_id` and `cloud_account_id`. Provider-specific behavior is confined to connectors.

```mermaid
flowchart TB
  U[User] -->|HTTPS| W[Next.js responsive web]
  M[Future React Native app] -->|HTTPS| API[FastAPI REST API]
  W -->|HTTPS| API
  API --> AS[Account service]
  API --> FS[File and search service]
  API --> DS[Download and media service]
  AS --> PL[CloudProvider boundary]
  FS --> DB[(PostgreSQL metadata index)]
  DS --> PL
  API --> R[(Redis)]
  R --> C[Celery workers]
  C --> PL
  C --> DB
  PL --> TB[TeraBox connector]
  PL --> MG[MEGA adapter]
  TB --> TBC[TeraBox Open API]
  MG --> MS[Isolated SDK or MEGAcmd runtime]
  MS --> MGC[MEGA cloud]
  API --> SM[Secret manager / envelope encryption]
  C --> SM
```

## Component responsibilities

- **Clients:** render capabilities and normalized states; never receive provider credentials.
- **FastAPI:** application authentication, ownership authorization, orchestration, pagination, error mapping, and short-lived media authorization.
- **Provider contract:** connect/disconnect, account info, list/get, auth health, download/stream targets, normalization, and capability discovery. Unsupported operations fail explicitly.
- **PostgreSQL:** source of truth for users, account metadata, normalized index, checkpoints, jobs, and audit references.
- **Redis/Celery:** background sync, account checks, token refresh, download, cleanup, retry, and per-account locks. Jobs are idempotent.
- **Credential store:** managed secrets or encrypted database fields with managed keys; credentials are separate from ordinary metadata.
- **MEGA adapter:** process/service boundary selected only after the Phase 4 proof of concept; no global session.

## Key flows

Browsing and search read PostgreSQL, not every provider. Sync workers fetch and normalize provider metadata. Content access reauthorizes ownership, resolves a fresh provider target, and streams without whole-file buffering. TeraBox refresh is serialized per account. MEGA runtime state is isolated per account.

## Normalized states and errors

Account states: `CONNECTING`, `SYNCING`, `CONNECTED`, `DEGRADED`, `REAUTH_REQUIRED`, `AUTH_FAILED`, `RATE_LIMITED`, `DISCONNECTED`, `DISABLED`, `ERROR`.

Provider errors map to `AUTH_REQUIRED`, `AUTH_EXPIRED`, `AUTH_REVOKED`, `NOT_FOUND`, `PERMISSION_DENIED`, `RATE_LIMITED`, `PROVIDER_UNAVAILABLE`, `NETWORK_ERROR`, `INVALID_REQUEST`, `FILE_UNAVAILABLE`, `UNSUPPORTED_OPERATION`, or `UNKNOWN_PROVIDER_ERROR`.

## Implementation phases

0. Discovery documents and ADRs (this deliverable).
1. Monorepo, Compose, FastAPI, PostgreSQL, Redis/Celery, Next.js, migrations, auth, CI and tests.
2. Minimal TeraBox connector: connect, token lifecycle, account/listing, normalization and sync, only after official portal verification.
3. TeraBox browser, filters, search, basic tested download and errors.
4. Isolated MEGA SDK versus MEGAcmd proof of concept.
5. MEGA connector only after the spike passes.
6. Unified cross-provider UX and download manager.
7. React Native/Expo client using the same API.
8. Optional mutations, transfer, thumbnails, collections and scheduled policies.

## Recommended MVP

Prioritize secure app auth; one or more TeraBox accounts; proven TeraBox refresh locking, metadata sync/search, and basic download; then a proven isolated MEGA strategy with one- and multi-account tests, listing, indexing, download and documented streaming behavior. Include responsive account/file/download status UX. Exclude upload, move, rename, delete, provider-to-provider copy, object storage, OpenSearch and Kubernetes.

## Principal risks and gates

| Risk | Mitigation / release gate |
|---|---|
| TeraBox portal facts cannot be independently extracted | Manual official-portal verification and captured endpoint/schema test notes before connector code |
| Single-use refresh race | Per-account distributed lock, re-read, transactional credential rotation, concurrency test |
| MEGA process/cache cross-account leakage | Dedicated spike; isolated runtime/cache; adversarial concurrent-account test |
| Provider range/rate/API uncertainty | Mark unknown; real provider proof of concept before capability is exposed |
| Credential compromise | TLS, managed keys/secrets, least privilege, redaction, audit and rotation |
| Stale metadata | visible freshness, resumable sync, on-demand validation for content operations |
| Backend bandwidth/resource exhaustion | direct authorized target when safe; otherwise bounded zero-copy proxy, quotas and cancellation |

## Decision records

See `docs/adr/ADR-001.md` through `ADR-008.md`. Deployment details are in `deployment-architecture.md`; data, API, sync, and media boundaries are specified in their dedicated documents.
