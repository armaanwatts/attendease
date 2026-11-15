# AttendEase — Resend transactional email setup

This branch stages password reset and initial-owner verification via Resend. Email is **disabled by default** until two private Render environment variables are present.

## 1. Verify a sending domain
1. In https://resend.com/domains add a domain or subdomain you control, e.g. `mail.example.com`.
2. Add **the exact DNS records Resend displays** at your DNS provider. Wait for Resend to mark the domain **Verified**.
3. Use a branded sender on the verified domain, e.g. `AttendEase <verify@mail.example.com>`. Do not use an unverified university domain or a Gmail From address.

## 2. Create a least-privilege API key
At https://resend.com/api-keys create a **Sending access** key, restricted to the verified domain where supported. Do not paste the key into ChatGPT or commit it to GitHub.

## 3. Configure Render privately
For the AttendEase web service, add these environment variables in **Environment**:
- `RESEND_API_KEY` — secret Resend API key
- `ATTENDEASE_FROM_EMAIL` — `AttendEase <verify@mail.example.com>` (replace with your verified domain)

Render redeploys/restarts when environment changes are applied. Never put these secret values in `render.yaml` or source control.

## 4. Validate
After the code has been tested and merged, request a password-reset code for your own existing account. Confirm the message is delivered and that an expired, replayed, or incorrect code is rejected. Confirm the new password works and previously issued sessions no longer work.

## Current scope
- One-time owner email verification is implemented for **new** installations only. The existing founding Super Admin account is already activated.
- Password reset requests and confirmation are implemented.
- **Not implemented yet:** MFA, teacher/student invitations, verification of all newly registering users, mail webhooks, audited backup restores, and full university identity proofing.
- Do not enable public registration or import real university student records until the missing controls are completed.

## Safety
Resend sending is unavailable without both environment variables. If delivery fails, the code is invalidated and the client receives a generic provider error. Never log OTPs, API keys, or secrets.
