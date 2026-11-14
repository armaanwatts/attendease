# AttendEase 2.0 — Non-demo Release Candidate

A working attendance-management PWA built using FastAPI, SQLite, signed QR challenges, offline claim storage, teacher reconciliations, role drafts, student appeals, reporting and responsive editorial-style dashboards.

## Release status

**Release candidate, not a security-audited institutional production launch.** This repository contains working application code and a proposed paid Render Blueprint using persistent SQLite storage. Before processing real student/guardian data, complete security review, disaster-recovery testing, MFA, email/identity verification, institutional compliance, and an appropriate rollout process.

No sample/demo users are seeded in this configuration. Public account registration is disabled by default. The first account can be activated **once** with a one-time setup code; this is a deployment bootstrap code, **not email-delivered OTP verification**.

## Initial platform Super Admin

Configured email: **Armaan.watts2007@gmail.com**. The first activation creates a `platform_admins` record with role `superadmin` and an owner-level personal HQ workspace. Platform Super Admin is recorded but does **not** bypass workspace access control or grant silent access to other institutions' student records. Full platform governance tooling remains future work.

### First setup

1. Provision a persistent database and application secret. For Render, review the attached `render.yaml` and its **paid Starter service + 1 GB disk** before approving.
2. Generate a random 10-digit setup code privately and calculate its SHA-256 hash; set the hash as `ATTENDEASE_BOOTSTRAP_CODE_SHA256` in Render secret environment settings. Keep the plaintext code private and never put it in Git.
3. Set `ATTENDEASE_BOOTSTRAP_EMAIL=Armaan.watts2007@gmail.com`, `ATTENDEASE_DEMO_SEED=0`, `ATTENDEASE_PUBLIC_DEMO=0` and `ATTENDEASE_SIGNUPS_ENABLED=0`.
4. Visit the deployed site. The first-screen activation asks for the configured email, the 10-digit code and a **new password of at least 14 characters**.
5. After success, the activation endpoint refuses another initial account. Remove `ATTENDEASE_BOOTSTRAP_CODE_SHA256` from the Render environment afterward. Sign in with your chosen password.

The code expires two hours after the running process starts and is rate-limited; if expired, rotate the setup hash and restart the service. Setup-code possession alone is **not proof of ownership of the email address**. Configure proper email-verification/password-reset delivery before real users onboard.

## Local run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
export ATTENDEASE_SECRET=$(python -c 'import secrets;print(secrets.token_hex(48))')
export ATTENDEASE_BOOTSTRAP_EMAIL='Armaan.watts2007@gmail.com'
# Set ATTENDEASE_BOOTSTRAP_CODE_SHA256 to the SHA-256 of a privately generated code.
python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. The app will show initial owner activation when no users exist.

## Tests

```bash
python -m pytest -q
```

## Known production blockers

- User sign-up, invitations, password reset and verification emails are not complete.
- Multi-factor authentication, institutional SSO, guardians and independent institution verification are not complete.
- SQLite on a single paid Render instance provides persistence but not high availability; test restore procedures and plan PostgreSQL migration for scale.
- The platform Super Admin role is recorded but cross-workspace governance workflows are not yet implemented.
- Offline QR claims provide technical validation, not proof of classroom presence.
- Full independent security testing and compliance assessment are outstanding.

Do not claim certification, regulatory compliance or complete enterprise readiness from this release.

## Free Render deployment

`render-free.yaml` creates a free Render web service (with no persistent disk) and requires a private `DATABASE_URL` pointing to a separate persistent PostgreSQL database, such as Neon Free. This prevents losing login accounts and attendance on Render idle shutdown. The application auto-initializes its schema at startup.

**Important:** Free hosting is intended for a personal evaluation or submission preview, **not official educational records**. No email-delivered OTP, MFA, verified institutions, disaster-recovery testing, or formal compliance assessment have been completed. Keep registration disabled and use fictitious classroom data.

The first-owner activation uses a separately configured 10-digit deployment setup code. The setup code is *not* an email OTP; configure email verification and MFA before launching with actual users.
