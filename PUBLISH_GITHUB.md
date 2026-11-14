# Publish AttendEase 2.0 without replacing the existing app

The previous AttendEase implementation is on the `main` branch of `armaanwatts/attendease`. **Do not overwrite it**. Create a distinct branch from the contents of this release package.

## GitHub web interface (simplest)

1. Open your existing private repository in GitHub, create the branch `attendease-v2-submission` from `main`.
2. Upload the **contents** of the extracted release folder into that branch (not the ZIP itself). Keep `render.yaml`, `server.py`, `requirements.txt` and `web/` at the repository root. Existing unrelated legacy files from `main` should be removed from the branch before deploying to avoid confusion; leave `main` unchanged.
3. Confirm the branch contains `render.yaml`, `server.py`, `web/index.html`, `web/app.js`, and `web/logo-mark.webp`.
4. In Render, create a *new* Python web service for this branch or a Blueprint from this branch. Do not modify the older Vercel deployment.
5. Render's configuration must use `ATTENDEASE_PUBLIC_DEMO=1` and synthetic seed data. Never enter real information.

## Safer terminal alternative

From a **newly extracted copy** of this release package (not from within the old repository), run:

```bash
git init
git switch -c attendease-v2-submission
git add .
git commit -m 'AttendEase 2.0 submission demo'
git remote add origin https://github.com/armaanwatts/attendease.git
git push -u origin attendease-v2-submission
```

Authenticate with your own GitHub credentials or GitHub CLI when prompted. Check the file list first; `.env`, `.local-secret`, databases, and credentials must never be committed. This only pushes the new branch, leaving the existing `main` branch intact.

## Render checks

Select the intended Render workspace and the new `attendease-v2-submission` branch. Set the build command to `pip install -r requirements.txt`, the start command to `uvicorn server:app --host 0.0.0.0 --port $PORT`, and the environment variables from `render.yaml`. If using Blueprint deployment, point it to the same branch. Verify that `/api/health` returns success before sharing the public URL.

**Hosting status for this package:** Prepared and locally tested, **not yet deployed**. Do not claim that a live website exists until the new service is live and its URLs are verified.
