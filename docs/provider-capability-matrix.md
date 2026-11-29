# Provider capability matrix

Status values: **Verified in official docs** means documented for the selected official tool, not integrated here. **Provisional** must be checked manually in the official portal. **UNKNOWN — REQUIRES PROOF-OF-CONCEPT** means the product must not expose or claim the capability yet.

| Capability | TeraBox Open Platform | MEGA official SDK / MEGAcmd | MVP disposition |
|---|---|---|---|
| Authentication | Provisional: authorization-code and device-code modes | Verified: MEGAcmd email/password creates a session; exact backend SDK flow unknown | Provider-specific connection UI |
| Application credentials | Provisional: `client_id`, `client_secret`, `private_secret` | SDK/app configuration details UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Server only |
| Session/token lifetime | Provisional: access 2 days; refresh 30 days and single-use | Verified: MEGAcmd session survives until logout or killed | Health/reconnect required |
| Token refresh | Provisional replacement token pair and API domain behavior | Not OAuth; exact SDK session restoration behavior UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Provider-specific auth manager |
| Account info | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Required |
| List folders/files | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Verified generally by official client tooling; exact adapter API/pagination UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Required |
| Search | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | MEGAcmd offers scriptable commands; connector semantics UNKNOWN — REQUIRES PROOF-OF-CONCEPT | PostgreSQL index first |
| Pagination/cursors/delta feed | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Checkpoint if available; fallback bounded traversal |
| Download | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Verified: MEGAcmd `get`/scripted download | Required and tested |
| Streaming | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Verified: MEGAcmd can WebDAV-serve a file; production suitability UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Capability off until proven |
| HTTP range behavior | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Must test 206, seek and resume |
| Stable/direct URLs and expiry | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Resolve just in time |
| Upload/rename/move/delete | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Official tooling offers file management; adapter semantics UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Out of MVP |
| Rate limits / retry headers | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Conservative limits/backoff |
| Error codes | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Build mapping from tested official path |
| Regional API domain | Provisional: token-associated domain cached no more than one hour | Not indicated | Verify before code |
| Multi-account concurrency | Required; behavior UNKNOWN — REQUIRES PROOF-OF-CONCEPT | MEGAcmd command server documents one logged-in entity at a time; isolation method UNKNOWN — REQUIRES PROOF-OF-CONCEPT | Mandatory gate |
| Web/mobile | Backend-driven | Backend-driven | Responsive web first |

A provider website's consumer UI is not evidence that an integration capability exists. Capabilities are enabled only after official documentation review plus an exercised test against the selected official API/tooling.

## Primary sources and verification status

- [TeraBox integration portal](https://www.terabox.com/integrations/docs?lang=en): live, but client-rendered content was not extractable during Phase 0. All detailed TeraBox facts inherited from `INSTRUCTIONS.md` are **provisional and require manual official portal verification before connector code**.
- [MEGA SDK repository and README](https://github.com/meganz/sdk): official client access engine, C++ API and examples; README explicitly identifies MEGAcmd as an SDK-based scriptable application.
- [MEGAcmd User Guide v2.5.0](https://github.com/meganz/MEGAcmd/blob/master/UserGuide.md): login/session/cache/scriptability/download and one-login operational facts.
- [MEGAcmd WebDAV guide](https://github.com/meganz/MEGAcmd/blob/master/contrib/docs/WEBDAV.md): file streaming, local-by-default service, persistence, TLS notes and one-server configuration.

Re-check sources and provider terms immediately before implementation; current official documentation wins.
