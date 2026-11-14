# Deploy an AttendEase 2.0 preview on Render

**Important: This is a publicly reachable, shared demo using synthetic data only. It is not an institutional production service.**

The included `render.yaml` creates a Free Render Python Web Service. An automatically generated secret is supplied through a protected environment variable and HTTP cookies require HTTPS.

## Steps

1. Push these extracted source files (but not local databases, `.env`, `.local-secret`, or demo screen captures) to a private GitHub repository or a non-production branch. The `render.yaml` must be at the root of the chosen source directory.
2. In Render, connect the GitHub repository. Choose **New → Blueprint**, select the repo/branch, and confirm the resources from `render.yaml`.
3. Wait for deployment to finish, then open the resulting Render service URL. The startup health path is `/api/health`.
4. The sign-in screen lists the synthetic demo accounts (`admin@attendease.local`, `teacher@attendease.local`, etc.) and the published demo password. **Never use those accounts for real student data.**
5. Verify login, classroom sessions, QR scan flow and the public-demo warning. Browser QR scanning needs HTTPS and browser `BarcodeDetector` support.

## Limitations of the Free preview

- The SQLite file is stored in `/tmp/` and all modifications can disappear when the service restarts, redeploys or spins down.
- Anyone accessing the preview has shared demo logins and can change sample records. Public self-registration and new workspace creation are disabled.
- Render Free web instances spin down after inactivity and may take time to wake up.
- The system is missing SSO, MFA, complete tenancy security review, verified institutional onboarding, comprehensive audit preservation and backups.

## Production path (not covered by this Blueprint)

Do not simply change the `plan` property to claim this service is production-ready. First implement a PostgreSQL migration, automatic backups, migrations, credential rotation, institutional onboarding, MFA, recovery, invitation flows, privacy controls, security testing, incident management and permission review. Remove all demonstration users and passwords. The current source directly uses SQLite, so merely setting `DATABASE_URL` to Postgres will not work.

## Local preview parity

```sh
ATTENDEASE_PUBLIC_DEMO=1 ATTENDEASE_DEMO_SEED=1 ATTENDEASE_DB=/tmp/attendease-preview-local.sqlite3 uvicorn server:app --host 127.0.0.1 --port 8000
```

For local HTTP testing, `ATTENDEASE_SECURE_COOKIE` must remain `0`. When hosted behind Render HTTPS, the Blueprint sets it to `1`.
