# AttendEase 2.0 — Teacher-only architecture and release gates

## Architecture decision

No student accounts, student workspace, student login or student attendance dashboard. Keep institution-owned and educator workspaces and a private staff-facing teacher/admin dashboard. Existing student-account rows, claims, appeals and historical attendance are preserved for compatibility and audit purposes, but their previous student-login pathways are retired.

## Student check-in protocol

1. Teacher creates a session and displays its signed QR, updated every 30 seconds.
2. The QR opens `/checkin?t=AE3:...` on the student's phone.
3. The public start API validates signature, slot (current or previous 30s), institution/pilot status and class time, then issues a one-use, three-minute server ticket.
4. Student enters a registered ID and captures a front-camera JPEG. The consent notice discloses purpose, private teacher access, limited retention and teacher-assisted alternative.
5. Server matches the student ID to the specific enrolled class without revealing the roster; validates image, consent, ticket, deadline and attendance status.
6. Server strips image metadata, re-encodes and AES-GCM encrypts it; creates a unique session+student submission. An existing non-final manual attendance status triggers a `flagged` submission; otherwise `provisional`.
7. `provisional` still maps to `unconfirmed` attendance. Teacher reviews flags and can confirm/flag/reject with an audit note. After class, teacher can batch-finalise unflagged provisional submissions. Administrator corrections to finalised attendance are logged separately.

## Data model

**Retained**: `users`, `workspaces`, `memberships`, `classes`, `learners`, `enrolments`, `class_sessions`, `challenges`, `attendance`, `claims`, `appeals`, `audits`, `custom_roles` and other existing tables.

**Added**: `checkin_tickets(id,session_id,expires_at,used_at)` and `selfie_checkins(id,session_id,learner_id,status,photo_cipher,created_at,expires_at,reviewed_by,reviewed_at,review_note)` with unique session+learner. Encrypted photo bytes live in `photo_cipher`; metadata is retained for the audit of submissions after photo erasure.

**No migration deletes existing student rows.** Student-only authentication is denied, and new roster entries cannot link to student accounts.

## Risks and compensating controls

- **Shared QR and identity spoofing:** Rotating QR, one-use ticket, roster ID validation, duplicate detection, short session window, provisional status and teacher review. Still not proof of on-site presence; teacher discretion is required.
- **Sensitive selfies:** No gallery upload in normal UI, explicit notice, encrypted data at rest, private teacher-only access, no-store response headers, resize/re-encode strips metadata, 48h default retention, optional manual alternate. A malicious client can forge an image; do not promise camera liveness.
- **Duplicate claims:** Unique session/learner database constraint and ticket consumption. Deny duplicate attempts without overwriting finalised attendance.
- **Authorisation:** Class-scoped teacher permissions and workspace-level admin amendments. Cross-workspace protected private photo requests are rejected.
- **CSRF:** Existing custom request header and Origin enforcement on state-changing API calls. This is not a complete anti-bot solution. Free-tier memory rate limits are not shared across multiple instances or restarts.
- **Audit history:** Unmodified historical data and role management; new selfie events and amendments audited. Photo content not placed in logs or audit payloads.
- **Photo erasure:** Expired encrypted images are blanked on requests. For guaranteed deletion timing, deploy a scheduled worker/cron because free web services sleep.
- **Revocation and recovery:** Teacher MFA, university SSO, invitation-only onboarding, incident handling and backup/restore tests remain release blockers.

## Acceptance / QA

- Student QR valid only during class, expires quickly, and creates a one-use 3-minute ticket.
- Students cannot authenticate or access teacher dashboards, session rosters or selfie images.
- Public submitted student ID must match an enrolled roster ID.
- Camera image receives size/type/format checks and authenticated encryption before storage.
- Repeat submissions do not duplicate or silently replace attendance.
- Teacher permissions apply to queue and image retrieval; cross-workspace access is denied.
- Only valid provisional submissions are eligible for batch finalisation; flagged or rejected entries remain unresolved.
- Manual attendance and administrative correction remain possible and audited.
- The existing live university pilot is not reclassified as externally verified.
- External Resend API key, sending domain, institutional consent and retention job have separate configuration steps.

## Go/no-go

Run local tests and PostgreSQL staging migration. Obtain institution permission for photo collection, establish privacy retention/deletion policies, verify authenticated teacher accounts (including MFA), verify backups, and complete camera testing on iOS Safari and Android Chrome. Keep `ATTENDEASE_SELFIE_CHECKIN_ENABLED=0` until these gates are passed.
