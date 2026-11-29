# TeraBox integration plan

Status: provider-neutral OAuth/token storage foundation implemented; official TeraBox connector remains feature-gated. No TeraBox API operation has been implemented or exercised.

## Current implementation gate

Cloudway now dispatches persisted accounts through a provider factory, binds credential encryption to the actual provider/credential type, stores optional expiry/provider metadata, and has one-use hashed OAuth state storage ready for an approved authorization flow. TeraBox is intentionally not registered in the factory and remains unavailable in the UI until the official contract is verified.

The application owner must obtain an approved TeraBox Open Platform application through the official integrations channel, keep `TERABOX_CLIENT_ID`, `TERABOX_CLIENT_SECRET`, and any required `TERABOX_PRIVATE_SECRET` in `.env` or a deployment secret manager, register the local callback `http://localhost:8000/api/v1/cloud-accounts/terabox/callback`, and later register `https://<production-domain>/api/v1/cloud-accounts/terabox/callback`. The production domain is currently undecided. A dedicated non-personal test account and redacted official reference/screenshots are required for the POC. Consumer cookie extraction, `ndus`, QR scraping, unofficial gateways, and password collection are prohibited.

## Evidence boundary

The official [TeraBox integration portal](https://www.terabox.com/integrations/docs?lang=en) is live, but its client-rendered documentation was not extractable during this review. Consequently, the following details come from `INSTRUCTIONS.md` and are **PROVISIONAL — REQUIRES MANUAL OFFICIAL PORTAL VERIFICATION BEFORE CONNECTOR CODE**:

- app credentials `client_id`, `client_secret`, `private_secret` and dynamic signing;
- authorization-code and device-code modes;
- access-token validity of about 2 days;
- 30-day, single-use refresh tokens returning replacement access/refresh tokens;
- prior access-token invalidation after refresh and retained refresh expiry behavior;
- token-associated regional API domain and a one-hour maximum cache recommendation.

Endpoint URLs, parameters, signature canonicalization, scopes, state/PKCE requirements, pagination, account/list APIs, errors, rate limits, file download/range behavior, and terms are **UNKNOWN — REQUIRES PROOF-OF-CONCEPT**.

## Manual verification checklist

A reviewer must capture portal page title/version/date and confirm every item above plus redirect URI rules, device flow UX, token response schema, expiry units, refresh replay behavior, regional-domain trust rules, list pagination/cursors, resource IDs, download URL lifetime, range support, quotas and error taxonomy. Store no portal secrets in notes. Update this document and ADR-004 if facts differ.

## Proposed connection flow

Prefer authorization code for web unless the portal review identifies a stronger requirement; evaluate device code for TV/CLI/mobile accessibility. Use unguessable, single-use, expiring `state` bound to user/session and intended redirect. Exchange code only on the backend. Never expose app or token secrets.

```mermaid
sequenceDiagram
  actor U as User
  participant FE as Frontend
  participant API as Backend
  participant TB as TeraBox
  participant S as DB/Vault
  participant Q as Queue
  U->>FE: Connect TeraBox
  FE->>API: POST connect
  API->>API: Create expiring state
  API-->>FE: Official authorization URL
  FE->>TB: Authorize
  TB->>API: Callback(code, state)
  API->>API: Validate and consume state
  API->>TB: Exchange code (server credentials/signature)
  TB-->>API: Token pair + metadata (provisional)
  API->>S: Encrypt/store credentials atomically
  API->>TB: Validate account/domain
  API->>Q: Enqueue initial sync
  API-->>FE: Connected / syncing
```

Repeated callbacks must be idempotent and may not create duplicate accounts. Associate by `(user_id, provider, provider_account_id)` after provider validation.

## Token manager and race control

Use proactive refresh at `expires_at - safety_window`, with one distributed lock per cloud account and database row/version protection. Never hold a database transaction across a provider network call; lock, re-read/version credentials, call provider, then conditionally replace encrypted values in a short transaction. The distributed lock needs lease renewal/fencing or the conditional version update remains authoritative.

```mermaid
sequenceDiagram
  participant W as API/Worker
  participant L as Redis lock
  participant DB as Credential store
  participant TB as TeraBox
  W->>DB: Read expiry/version
  alt token valid
    W->>TB: API request
  else near expiry
    W->>L: Acquire account lock
    W->>DB: Re-read latest pair/version
    alt another worker already refreshed
      W->>TB: API request with latest token
    else still expiring
      W->>TB: Refresh once (provisional)
      TB-->>W: Replacement pair
      W->>DB: Conditional atomic replace + audit
      W->>TB: API request with new token
    end
    W->>L: Release lock
  end
```

On ambiguous refresh failure, re-read persisted version before retrying. Do not blindly reuse a possibly consumed refresh token. Confirm revoked/expired behavior and map terminal failures to `REAUTH_REQUIRED`; never promise permanent connection.

## Connector shape

Implement only after verification: `begin_connect`, `complete_connect`, `disconnect`, `get_account_info`, paginated `list_folder`, `get_file`, `refresh_auth`, `check_connection`, metadata normalization, and proven download target/stream. Advertise capabilities dynamically; default unknowns to false.

## Proof and acceptance

Use a dedicated test application/account. Exercise callback replay, denied consent, wrong/expired state, signature fixtures, token expiry, simultaneous refresh workers, process crash between refresh and persistence, regional-domain changes, pagination, large trees, deleted resources, 401/403/404/429/5xx, URL expiry, range/resume, disconnect and reauthorization. A claim becomes verified only with official reference and dated test evidence.
