# Read-only metadata synchronization

## Implemented flow

`POST /api/v1/cloud-accounts/{id}/sync` performs an ownership-checked synchronous breadth-first traversal. The encrypted MEGA session is decrypted only for the operation. The provider lists `/`, then every discovered folder. MEGAcmd listing has no pagination, so the traversal is bounded by `MEGA_SYNC_MAX_ITEMS` (100,000 by default) and `MEGA_SYNC_MAX_FOLDERS` (10,000).

Provider items use the immutable normalized contract: provider ID, name, POSIX display path, parent path, folder flag, nullable size/timestamp/MIME. Folders and files are idempotently upserted by `(account_id, provider_id)`. Parent folder application UUIDs are linked after each folder flush. File extension, inferred MIME type, and audio/video classification are stored. UI reads query PostgreSQL only and never contact MEGA.

A scan timestamp is written to `last_seen_at`. Unseen rows are tombstoned only after the entire recursive traversal succeeds. Any provider, parse, or safety-limit failure rolls back all scan changes, preserves prior non-deleted records, and marks the account `degraded` with a safe error. A successful scan returns files/folders seen and tombstoned counts; no percentage is invented because MEGA does not provide a total.

## Read APIs

- `GET /api/v1/files?account_id=...` returns root folders and files, folders first.
- `folder_id` selects one folder; `q` performs case-insensitive account-wide name search independently of folder.
- `media_type=audio|video`, `limit`, and `offset` are supported.
- `GET /api/v1/folders/{id}/children` and `GET /api/v1/files/{id}` enforce ownership through the cloud account.
- Clients use application UUIDs only; MEGA handles and paths are never accepted by content endpoints.

## Current limitations

Sync is request-bound rather than a Celery job, and concurrent sync coalescing/leases, incremental change feeds, checkpoints, retries, and scheduling are not implemented. MEGA supplies no proven delta API in this integration, so every sync is a bounded full traversal. Write operations—upload, rename, move, and delete—are intentionally absent.
