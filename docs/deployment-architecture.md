# Deployment architecture

The shipped single-host topology and operations are described in the
[production runbook](production-runbook.md). The managed services below
describe a future multi-host design.

## Environments

Development starts with Docker Compose only after Phase 0: web, API, Celery worker/scheduler, PostgreSQL and Redis; optional isolated MEGA POC service/profile. Production uses managed PostgreSQL, managed Redis, a container platform, managed secret/KMS service and centralized observability. Do not introduce Kubernetes, object storage, CDN or OpenSearch until measured requirements justify them.

```mermaid
flowchart TB
  I[Internet] --> E[CDN/WAF or ingress]
  E --> W[Next.js web containers]
  E --> A[FastAPI containers]
  A --> P[(Managed PostgreSQL private network)]
  A --> R[(Managed Redis private network)]
  A --> S[Secret manager / KMS]
  R --> C[Celery worker pools]
  C --> P
  C --> S
  A --> T[TeraBox HTTPS API]
  C --> T
  A --> O[MEGA runtime orchestrator]
  C --> O
  O --> M1[Account-isolated SDK/MEGAcmd runtime]
  M1 --> M[MEGA cloud]
  W --> OBS[Logs metrics traces]
  A --> OBS
  C --> OBS
  O --> OBS
```

MEGA topology is provisional and must be selected by the POC. Any cache/session volume is account-scoped, restricted, encrypted as appropriate, and lifecycle-managed; WebDAV is loopback-only. Do not share a command server between accounts unless official evidence and tests prove safe (current guide indicates one logged-in entity per server).

## Network and identity

Expose only ingress HTTPS. Database, Redis, secret service and MEGA internal endpoints are private. Egress uses explicit provider HTTPS allowlists where feasible, DNS/redirect SSRF controls and audited network policy. Separate runtime identities for web/API/workers/MEGA orchestrator; each receives minimum database, queue and secret permissions. TLS is required in transit; managed services and volumes encrypt at rest.

## Scaling and reliability

Scale API statelessly; store sessions/state centrally. Separate worker queues and concurrency for sync, refresh, health checks, download and cleanup to prevent starvation. Rate/concurrency limits apply globally and per user/account/provider. Use rolling deployment with graceful drain/cancellation; schema migrations run as controlled jobs and are backward-compatible.

PostgreSQL has automated backups, point-in-time recovery and restore drills. Redis is not the sole source of truth; Celery jobs reconcile from database state. Define SLOs after baseline measurements for API availability/latency, sync lag and job completion. Multi-zone managed services are a production requirement appropriate to target availability.

## Secrets and supply chain

No secrets in images, Compose files, frontend environment, logs or Git. Inject short-lived workload identity or secret references at runtime; support key versioning/rotation. Pin base images/dependencies, generate SBOM, scan source/dependencies/images/secrets, sign images, run as non-root with read-only filesystem and dropped capabilities where practical. MEGA official tooling licensing and redistribution must pass legal review before image publication.

## Observability and operations

Centralize structured safe logs, metrics and traces with request/job/user/account/provider correlation IDs but no credentials, provider URLs or unneeded filenames. Alert on auth/refresh failure spikes, stale sync, queue age, provider errors/rate limiting, resource saturation, orphaned MEGA runtimes and temporary disk thresholds. Maintain runbooks for provider outage, secret compromise/rotation, stuck sync, failed cleanup, killed MEGA session and database restore.

## Optional later infrastructure

Add object storage only for measured temporary downloads/transcoding/thumbnails/transfers with lifecycle and encryption. Add CDN only where content authorization/cache semantics are safe. Add OpenSearch only when PostgreSQL benchmarks fail product SLOs. Adopt Kubernetes only if orchestration/scale requirements exceed the selected managed container platform.
