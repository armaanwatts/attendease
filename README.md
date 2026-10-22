# AttendEase — Vercel + Neon

Upload the files in this folder to the root of your private GitHub repository (do not upload `old_server.py`, which is provided only as a reference in the workspace and is excluded from the ZIP).

Vercel settings → Environment Variables (Production):
- `DATABASE_URL`: private Neon pooled PostgreSQL URL
- `ADMIN_EMAIL`: your own private admin email
- `ADMIN_PASSWORD`: unique 16+ character password; store it in a password manager

Vercel should detect the Flask `app` object in `app.py`; root routes and `/api/*` use the Flask app. Once committed, Vercel redeploys automatically. Test: `/api/me` should respond JSON (`{"user":null}` before login), and create your first admin with the configured `ADMIN_EMAIL` and `ADMIN_PASSWORD`. Admin account is inserted only if that email does not exist. Changing `ADMIN_PASSWORD` later does not reset it; use a secure password reset mechanism.

This is an early university pilot, not an audited production system. Student identity uses unverified self-registration; QR links can be shared offsite. Add university SSO, rate limiting, audit history, backups, and an attendance presence verification approach before using for official records.
