# Data model

PostgreSQL is the application metadata source of truth; providers remain authoritative for file bytes. Sensitive credentials are physically/logically separated and encrypted or represented by vault references. Use UUID app IDs, UTC timestamps, foreign keys, check constraints and explicit retention.

```mermaid
erDiagram
  USERS ||--o{ CLOUD_ACCOUNTS : owns
  CLOUD_ACCOUNTS ||--o| CLOUD_CREDENTIALS : authenticates_with
  CLOUD_ACCOUNTS ||--o{ FOLDERS : indexes
  CLOUD_ACCOUNTS ||--o{ FILES : indexes
  FOLDERS ||--o{ FOLDERS : contains
  FOLDERS ||--o{ FILES : contains
  CLOUD_ACCOUNTS ||--o{ SYNC_JOBS : synchronizes
  USERS ||--o{ DOWNLOAD_JOBS : requests
  CLOUD_ACCOUNTS ||--o{ DOWNLOAD_JOBS : serves
  FILES ||--o{ DOWNLOAD_JOBS : downloads
  CLOUD_ACCOUNTS ||--o{ PROVIDER_EVENTS : receives
  USERS {
    uuid id PK
    citext email UK
    string password_hash
    string identity_provider_id
    string display_name
    string status
    timestamptz created_at
    timestamptz updated_at
  }
  CLOUD_ACCOUNTS {
    uuid id PK
    uuid user_id FK
    string provider
    string display_name
    string provider_account_id
    string status
    boolean enabled
    timestamptz last_successful_check_at
    timestamptz last_sync_started_at
    timestamptz last_sync_completed_at
    string last_sync_error_category
    timestamptz created_at
    timestamptz updated_at
  }
  CLOUD_CREDENTIALS {
    uuid id PK
    uuid cloud_account_id FK,UK
    string credential_type
    bytes encrypted_payload
    string secret_reference
    string key_version
    bigint credential_version
    timestamptz expires_at
    jsonb provider_metadata
    timestamptz created_at
    timestamptz updated_at
  }
  FOLDERS {
    uuid id PK
    uuid cloud_account_id FK
    string provider_folder_id
    uuid parent_folder_id FK
    string parent_provider_folder_id
    string name
    string path_display
    boolean is_root
    timestamptz provider_modified_at
    timestamptz last_seen_at
    timestamptz deleted_at
  }
  FILES {
    uuid id PK
    uuid cloud_account_id FK
    string provider_file_id
    uuid parent_folder_id FK
    string name
    string path_display
    string mime_type
    string extension
    bigint size_bytes
    string checksum
    string media_type
    timestamptz provider_created_at
    timestamptz provider_modified_at
    timestamptz deleted_at
    timestamptz last_seen_at
  }
  SYNC_JOBS {
    uuid id PK
    uuid cloud_account_id FK
    string status
    string job_type
    jsonb cursor
    bigint files_seen
    bigint folders_seen
    timestamptz started_at
    timestamptz heartbeat_at
    timestamptz finished_at
    string error_category
  }
  DOWNLOAD_JOBS {
    uuid id PK
    uuid user_id FK
    uuid cloud_account_id FK
    uuid file_id FK
    string status
    int progress_percent
    bigint bytes_total
    bigint bytes_completed
    timestamptz started_at
    timestamptz finished_at
    string error_category
  }
  PROVIDER_EVENTS {
    uuid id PK
    string provider
    uuid cloud_account_id FK
    string provider_event_id
    string event_type
    string payload_reference
    timestamptz received_at
    timestamptz processed_at
    string status
  }
```

## Identity and constraints

Provider IDs are never globally unique. Unique indexes:

- `cloud_accounts(user_id, provider, provider_account_id)` where provider ID is available;
- `folders(cloud_account_id, provider_folder_id)`;
- `files(cloud_account_id, provider_file_id)`;
- `provider_events(provider, provider_event_id)` when events exist.

Enforce nonnegative sizes/counts, progress 0–100, valid enums, one credential row per account, and cascade/restrict behavior deliberately. `provider_metadata` holds non-secret, schema-versioned extension data only; secret values belong in encrypted payload/vault.

## Query indexes

Index account ownership/status; folder parent listings; file `(cloud_account_id, parent_folder_id, deleted_at)`; lowercase/trigram name; extension, media type and modified time; job status/created time. Begin search with PostgreSQL full-text/trigram and keyset pagination. Add OpenSearch only from measured need.

## Sync semantics

A traversal gets a `sync_run_id` or timestamp. Idempotent upserts update `last_seen_at`; deletion is marked only after a complete authoritative scope scan or explicit provider deletion event. Failed/partial scans never infer deletion. Store opaque cursor JSON with cursor schema/provider version. Retain a safe raw provider error reference separately from user-facing category.

## Sensitive data and retention

Credentials use encrypted payload plus key/credential version for optimistic rotation. Do not index or replicate decrypted material. Disconnect purges credential/session state and cancels jobs; metadata retention is a product/privacy policy decision. Download records expire after an operational audit window; temporary files are separately tracked and promptly deleted. Provider event payloads should be minimized or stored behind restricted references.

## Migration notes

Alembic owns forward/backward-safe schema changes. Introduce enums compatibly, backfill in bounded batches, create large indexes concurrently where supported, and test at 100, 10k, 100k and 1m metadata rows.
