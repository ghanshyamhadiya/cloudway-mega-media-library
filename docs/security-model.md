# Security model

## Assets and trust boundaries

Assets include application sessions, provider app secrets, OAuth/token material, MEGA session/cache and transient password, encryption keys, normalized private metadata, provider content streams, and audit records. Trust boundaries exist at client/API, API/provider, API/worker, service/database, service/secret manager, and MEGA runtime/cache. Provider credentials are never application-login credentials.

## Threat model and controls

| Threat | Required controls |
|---|---|
| Credential/session theft | TLS; HttpOnly Secure SameSite web cookies; CSRF defense; encrypted provider secrets; managed keys; no browser/mobile provider secrets; redact logs/errors/traces; short admin access paths |
| Cross-user access / IDOR / enumeration | derive user from authenticated session; ownership query on every account/file/job/media operation; opaque app IDs; never trust `account_ids`; deny by default; authorization tests |
| TeraBox refresh theft/race | account-scoped lock plus credential version/fencing; atomic replacement; minimal decrypted lifetime; `REAUTH_REQUIRED` on terminal failure |
| MEGA account takeover/cross-session leakage | transient password; encrypted opaque session; per-account runtime/cache; restrictive filesystem identity; remote-kill handling; secure logout cleanup |
| SSRF via provider URLs | connector-generated targets only; HTTPS allowlist from verified provider domains; reject redirects to unapproved/private/link-local/loopback addresses; resolve/revalidate DNS; no arbitrary fetch endpoint |
| Secret URL leakage | never log/return durable target; short-lived same-origin media endpoint; `Cache-Control: private/no-store` where appropriate; strip query data from telemetry |
| Malicious names/content/path traversal | store provider ID separately; UTF-8 validation; context-safe rendering; `Content-Disposition` encoding; generated temp filenames; canonical path containment; no execution; `nosniff` |
| Download abuse/resource exhaustion | per-user/account/IP quotas; bounded concurrency/bandwidth/timeouts; cancellation; range validation; backpressure; disk quotas and cleanup |
| API abuse/provider overuse | endpoint and provider-account rate limits; request size limits; retry budgets, backoff and circuit breaking; pagination caps |
| Broken disconnect/deletion | reauthenticate sensitive action; revoke/logout where supported; cancel jobs; delete session/cache and credential references; audit; defined metadata retention |
| Malicious uploads (future) | out of MVP; require malware scanning, quarantine, type/size limits and content-disposition policy before enablement |

## Credential ownership and storage

| Secret | Owner | Storage | Client access |
|---|---|---|---|
| TeraBox client ID | Application | server configuration | No |
| TeraBox client/private secrets | Application | managed secret manager | No |
| TeraBox code | Provider flow | transient, single use | No |
| TeraBox token pair | User authorization | encrypted credential row or vault reference | No |
| MEGA email | User | minimally displayed metadata | Limited |
| MEGA password, if required | User | transient memory only by default | submission only, never returned |
| MEGA session/cache | Provider session | isolated encrypted session store/runtime volume | No |
| Data-encryption keys | Application | KMS/HSM-backed key manager | No |

Use envelope encryption: per-record data keys, ciphertext with algorithm/key version and authenticated context binding `provider + cloud_account_id + credential_type`, master keys in managed KMS. Rotation rewraps data keys; emergency rotation supports credential revocation and reauthorization. Services receive least-privilege identities. Development uses ignored local secrets/environment only; never Git.

## Application auth

Hash passwords with a current memory-hard password hashing scheme and unique salts; support breach/rate controls and MFA later. Rotate sessions on login/privilege change, enforce idle/absolute expiry, revoke on logout, and protect registration/login against enumeration. Mobile later uses OS secure storage and backend-issued tokens; provider credentials remain backend-only.

## Audit and observability

Audit connect, reconnect, credential rotation, enable/disable, sync request, download creation/cancel, disconnect, account deletion, security configuration and admin access. Include timestamp, actor, action, target app ID, outcome, request ID and safe provider/error category; exclude names where unnecessary and all secrets/provider URLs. Protect audit integrity and define retention/access policy.

Structured telemetry may include request/user/account/job IDs, provider, duration and normalized outcome. Apply centralized redaction before logs, traces, error reporting or analytics.

## Secure lifecycle and incident response

- Connect: CSRF/state validation, backend exchange, account validation, encrypted persistence.
- Use: just-in-time decryption, account-scoped authorization, least capability.
- Disconnect: cancel work, provider revoke/logout if supported, terminate runtime, remove cache/credentials, mark disconnected, audit.
- User deletion: disable access immediately, cancel jobs, revoke providers, purge credentials and metadata under retention policy.
- Incident: rotate application/KMS secrets, revoke affected provider sessions/tokens, invalidate app sessions, preserve safe audit evidence, notify per policy.

## Validation gates

Before production: threat-model review; SAST/dependency/container/secret scans; authorization matrix tests; CSRF/SSRF/redirect/DNS-rebinding tests; refresh concurrency test; MEGA isolation test; path/range/parser fuzz tests; restore and key-rotation drills; penetration test. Unknown provider behavior remains disabled until proven.
