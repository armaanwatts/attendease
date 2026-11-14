# AttendEase 2.0 implementation map

## Runtime components

- `server.py` — FastAPI application, SQLite schema, identity/session cookies, scoped workspace API, attendance engine, HMAC-signed QR images, reconciliation, appeals, reports, admin role drafts and audit history.
- `web/index.html` — HTML shell.
- `web/app.js` — client-side UI, client-side QR capture, IndexedDB, AES-GCM prepared teaching packs, synchronisation, responsive dashboards.
- `web/styles.css` — light theme/responsive design.
- `web/sw.js`, `web/manifest.json`, `web/icon.svg` — PWA shell cache and install metadata.
- `tests/test_app.py` — end-to-end API integration coverage.

## Core data entities

`User → Membership → Workspace → Class → Enrolment → Learner`

`Class → AttendanceSession → SignedChallenge → CheckInClaim`

`AttendanceSession + Learner → AttendanceRecord`

`AttendanceRecord → Appeal → AuditedAmendment`

`Workspace → CustomRole / RoleDraft / RoleVersion → ScopedAssignment`

`Workspace → AuditEvent (hash-chained)`

The learner record is intentionally separate from the authenticated identity. This allows roster-only pupils with no account.

## Trust boundaries

Browser offline capture is provisional until server receipt. Signatures protect challenge authenticity, not physical presence. Offline teacher packs are locally encrypted; a stolen unlocked or compromised device can still expose data. Tenant isolation must be revalidated in an expanded test suite before any hosted production use.

## Release mapping

### Present in prototype

Workspaces, educator signup, demo workspace rules, signed online/offline QR challenges, manual attendance, prepared teacher offline packs, offline student claim queue, server validation, grace periods, simple reconciliation, student disputes, audit history, reports, custom-role drafts and limited approval.

### Next release priorities

1. Institutional identities, verification, SSO and MFA.
2. Institution-managed roles with comprehensive critical approval and safe rollout.
3. Stronger offline authorisation and conflict queue with per-device provenance.
4. Proper appeals UI for authorised reviewers, reporting period lock/amendments, permissioned mass operations.
5. Guardian/school workflows and comprehensive accessibility tests.
6. Production deployment using PostgreSQL, migrations, job workers, notifications, monitoring and backups.

The full 23rd decision (soft-locking reported attendance) was a recommendation, not user-confirmed; it is **not** silently enacted in this code.
