# AttendEase — Safe GitHub starter

This folder is cleaned for a **private source-code repository**. It contains no student database and no default admin password.

**NOT YET VERCEL READY.** The current backend uses a long-running Python `ThreadingHTTPServer` and SQLite. Vercel production deployment will require rewriting the API as a supported web framework/serverless entrypoint and switching persistence to hosted PostgreSQL (or using a suitable persistent Python host instead). Do not use Vercel's static upload alone; teacher login, QR check-in, and saving records won't work.

## Local setup

1. Install Python 3.10+.
2. Run: `python3 -m pip install -r requirements.txt`
3. Set `ADMIN_EMAIL` and a new unique `ADMIN_PASSWORD` in the terminal environment (do not store them in GitHub).
4. Run: `python3 setup_superadmin.py` once.
5. Run: `python3 server.py`
6. Open `http://localhost:8000`.

Students can self-register. Teacher accounts must be made by the super admin. Teacher QR sessions last five minutes; teachers may manually correct attendance.

For production: HTTPS; university identity verification; brute-force login protections; secret management; database backups; audit logs; privacy practices; and a hosted persistent database are still needed. Do not deploy with live student information until these have been addressed.
