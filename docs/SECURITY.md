# Security and limitations — AttendEase 2.0 prototype

**Not production-ready. Do not use with real personal or minor records.**

## Existing protections

- Server-side workspace membership and class teacher checks.
- Scrypt password hashing, opaque httpOnly sessions, SameSite cookies, basic origin/header anti-CSRF defence and a rudimentary login rate limit.
- HMAC-signed QR challenges, roster-bound check-in identity, idempotent claim IDs, duplicate classification and trusted server-receipt timestamps.
- AES-GCM teacher pack encryption with PBKDF2 passphrase-based keys; no raw roster in app-shell caching.
- Restricted custom-role permission catalogue; draft publication requires a different authorised administrator; assignments prevent trivial self-grants.
- Audited attendance operations with an application-level chained HMAC event log.

## Gaps that must be closed before handling real student records

1. **Identity and access:** institution verification, robust invitation flows, institutional SSO, MFA/passkeys, organisation-managed recovery, account-link verification, disabled/offboarded membership flows and periodic access review.
2. **Offline trust:** pre-authorised offline capabilities with expiration, revocation checks, offline conflict reviews, detection of clock manipulation where possible, offline replay analysis and stronger locally protected credentials. Web-based student QR claims are not proof of physical classroom presence.
3. **Browser security:** external security review, complete CSP (with hashes/nonces), comprehensive CSRF strategy, security headers, client-side threat modelling, secure browser storage retention, safe offline passphrase UX and mobile-device security tests. IndexedDB QR claims contain signed tokens; these are **not encrypted** in this prototype.
4. **Data governance:** data minimisation, lawful consent and notices, jurisdiction-specific schoolchild and guardian safeguards, record retention and deletion, student appeal rights, incident response, backups, data export control and permanent reporting snapshots.
5. **Enterprise control:** robust critical permission approvals, independent recovery contact verification, protected role version rollout, privileged-account emergency revocation, independently preserved audit trails, monitoring, SIEM export and protection against self-hosted infrastructure operators changing the DB or code.
6. **Infrastructure:** database migrations, PostgreSQL row-level tenancy strategy, transaction isolation, background queues, traffic shaping, external key management, automatic encrypted backups, disaster recovery and security testing.

## Important truthfulness constraint

An HMAC signature can establish that a QR challenge was issued by this AttendEase instance. It does **not** establish **where or when** a student scanned it while offline. The received timestamp is trusted for **server arrival only**; device-reported local times are unauthenticated claims. The product must not advertise fraud-proof, GPS-verified or confirmed physical presence.

## Audit claims

The hash chain is meaningful for detecting application-level tampering only if the secret and an independently stored reference are protected. An administrator with root/DB/secret-file access to a self-hosted server can defeat it. Do not represent this as absolute immutability.

## Important local development files

Do not commit or share `attendease.sqlite3`, `*.sqlite3-wal`, `*.sqlite3-shm`, `.local-secret`, `.env` or private student data. The provided ZIP excludes all runtime secrets and databases.

## Submission release safeguards (November 14, 2026)

- API responses use `Cache-Control: no-store`, and responses include restrictive framing, MIME, content-security and browser-permission headers.
- Spreadsheet-leading formula content is prefixed when exporting potentially user-controlled CSV values. Treat exports as sensitive and continue to protect downstream spreadsheet workflows.
- Batch QR ingestion processes items in individual SQLite write transactions, preserving duplicate checks and audit changes together.
- The custom-role catalogue is limited to authorised role administration permissions.
- Public demonstration mode disables registration and new workspace creation; it is **still a shared mutable synthetic demo**, not secure multi-tenant production hosting.

These safeguards reduce some demo-level risks but are not a comprehensive penetration test or production security audit.
