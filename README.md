# AttendEase 2.0 — Teacher-only attendance with public QR + selfie check-in

AttendEase is an institutional attendance application for **teachers and administrators**. Students do not need accounts, workspaces, passwords, or dashboards. They scan a classroom QR code, enter their registered student ID, capture a live browser-camera selfie, and submit a provisional check-in.

**Status:** Implemented and locally tested; not approved for official university attendance or biometric/photo collection until the institution authorises it and security review is complete. The current production website is unchanged until this feature branch is deliberately deployed.

## User journeys

**Teacher** — Log in → select workspace → create class and roster → create session → display rotating QR → review flagged selfies → finalise unflagged provisional submissions after the session → export records. Teachers can also mark attendance manually or prepare an encrypted offline roster.

**Student** — Open the QR link `/checkin?t=...` → enter roster student ID → grant camera access → capture selfie → acknowledge photo collection notice → submit → receive a provisional confirmation. No student profile, login, account, gallery upload, or attendance dashboard.

**Administrator** — Manages rosters, correction rights, class assignments and audit history. The founding platform Super Admin + workspace creator retains an audited self-publication override for custom role drafts. Finalised records can be amended by authorised administrators with a reason.

## Architecture

- FastAPI backend, responsive editorial teacher dashboard, standalone mobile student check-in page.
- Existing Neon PostgreSQL (or SQLite for local development). **Non-destructive schema additions**: `checkin_tickets` and `selfie_checkins`. Legacy student-account and attendance tables are preserved for archival integrity; student-only login is disabled.
- HMAC-signed `AE3` QR rotates every **30 seconds**. Each valid scan mints a separate **3-minute, one-use submission ticket**. Teacher's session must be in its scheduled window. QR availability does not prove physical presence or prevent off-site forwarding.
- Live browser camera captures a JPEG. Server enforces image dimensions/byte limits, re-encodes JPEG, strips metadata, and encrypts it with AES-GCM using a key derived from the persistent `ATTENDEASE_SECRET`.
- Selfies are stored as encrypted private database data and returned only to authorised class teachers/admins through authenticated, no-store endpoints; no facial recognition or public image URLs.
- One submission per roster ID per session. Conflicts with an existing manual status are flagged. Valid submissions remain `unconfirmed` pending teacher finalisation. After class, an authorised teacher can batch-finalise unflagged submissions as Present; flagged/rejected submissions remain unresolved for manual review.
- Photo payloads are blanked after **48 hours by default** (1–72 configurable) on the next application/database activity after expiry. On a sleeping free-tier instance, actual deletion may be delayed; schedule an external purge job for a guaranteed deadline.
- Existing class, membership, workspace, report and audit access checks remain. Administrator attendance amendments require a documented reason and are audited.

## Deployment feature flag

To prevent unapproved selfie collection, **photo-based check-in is disabled by default**. Configure `ATTENDEASE_SELFIE_CHECKIN_ENABLED=1` only after the institution approves the pilot's photo policy, provides a non-photo manual alternative, and validates access controls. The teacher dashboard supports the new QR UI but the server will return `503` while the feature is disabled.

Never enable shared demo accounts in a production deployment. Store secrets only in Render environment settings, never GitHub.

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | Private persistent PostgreSQL connection URL, e.g. Neon |
| `ATTENDEASE_SECRET` | Long, persistent, random server secret. **Do not rotate without re-encrypting existing photos.** |
| `ATTENDEASE_SECURE_COOKIE` | `1` behind HTTPS |
| `ATTENDEASE_PRODUCTION` | `1` to enforce production boot checks |
| `ATTENDEASE_DEMO_SEED` | `0` for live |
| `ATTENDEASE_PUBLIC_DEMO` | `0` for live |
| `ATTENDEASE_SIGNUPS_ENABLED` | `0` until teacher invitations and verification are implemented |
| `ATTENDEASE_SELFIE_CHECKIN_ENABLED` | `0` by default; set `1` only after institution-approved safeguards |
| `ATTENDEASE_SELFIE_RETENTION_HOURS` | 48 by default; min 1, max 72 |
| `ATTENDEASE_BOOTSTRAP_EMAIL` | Existing owner email for a fresh installation's Super Admin setup |
| `RESEND_API_KEY` / `ATTENDEASE_FROM_EMAIL` | Optional verification/recovery email; requires verified sender |

See [`docs/TEACHER_ONLY_ARCHITECTURE.md`](docs/TEACHER_ONLY_ARCHITECTURE.md) for the threat model and limitations.

## Local development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
export ATTENDEASE_DEMO_SEED=1 # Synthetic local fixture only
export ATTENDEASE_SELFIE_CHECKIN_ENABLED=1 # Local synthetic QA only
python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. Test local accounts are synthetic only (see `tests/test_app.py`). `pytest -q` runs the backend regression suite. Camera requires localhost or HTTPS; a student should scan the displayed QR on a phone with connectivity to the server. Do not use real student photos in development.

## Limitations before official university use

- School/university authorisation and institutional privacy notices are not independently verified.
- MFA, secure teacher invitations, role recovery and email verification for all staff are incomplete. The Resend branch supports initial owner verification and password reset but sending still needs configuration.
- No proof of physical presence, liveness detection, biometric comparison or reliable protection against shared QR/ID impersonation. **Do not make punitive decisions solely from selfies.**
- Browser camera capture can be forged by a modified client; the server cannot independently prove the file came from an actual camera.
- Free hosting may sleep. Confirm database backup/restore, monitoring, abuse controls and a scheduled photo-erasure process before real use.
- Existing student accounts and attendance records are retained but student sign-in and new student-account linking are disabled. Existing signed offline student QR challenges are retired. Teacher-only encrypted manual offline rosters remain available.

## License

See `LICENSE` for the original project's terms.

## Platform Super Admin approvals (staged)

An authenticated platform Super Admin can use the **Approvals** page to review pending role drafts, existing attendance appeals, and provisional or flagged selfie submissions **in a workspace where they are an active member**. The Super Admin can publish their own role drafts, assign a custom role to themselves, and review an attendance appeal even when they made the prior decision. Each override is explicitly identified in the audit log. Ordinary administrators retain existing separation-of-duties restrictions.

This applies only to **internal application approvals**. It does not verify an institution, authorise access to other workspaces, replace consent for student photos, or permit bulk acceptance of flagged selfies. Teacher-only check-in and selfie collection remain disabled on the live deployment pending a separate approved release and privacy review. See `docs/SUPERADMIN_APPROVALS.md`.
