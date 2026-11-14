# AttendEase 2.0 — Submission Overview

**Project category:** Education technology / attendance management

**Submission type:** Functional, locally runnable MVP and public-demo-ready source package. **Not a production-certified institutional system.**

## Problem

Attendance recording is often repetitive, fragmented, and dependent on stable connectivity. QR-based systems can incorrectly record students as absent when devices fail to synchronise, while institutions need delegated responsibilities, accessible evidence, and accountable corrections.

## Proposed solution

AttendEase 2.0 is a multi-workspace, open-source attendance prototype that provides teacher, student, administrator, and independent educator workflows in one responsive web application. It combines online/queued offline QR claims, manual roll call, reconciliation, correction requests and audit history. The system deliberately does not claim that a signed QR proves physical presence.

## What the evaluator can actually try

| Capability | Demonstrated in this release |
|---|---|
| Local institutional and independent educator demo workspaces | Yes |
| Password login / browser sessions | Yes (prototype authentication) |
| Teacher classes, learners, sessions, QR code | Yes |
| Student check-in claim queue and server synchronisation | Yes |
| Offline encrypted teacher session pack | Yes, requires preloading |
| Roster-bound server-side claim validation and duplicate detection | Yes |
| Reconciliation and batch finalisation after grace period | Yes |
| Student appeals and independently authorised review | Yes |
| Institution-scoped role drafts / approvals | Limited demonstrator |
| CSV reports and security event history | Yes |
| Accessible responsive editorial UI and selected logo | Yes |
| Full real-world institution verification, SSO, MFA, guardian portal, Postgres SaaS | Not yet implemented |

## Design philosophy

**Fairness:** missing QR check-ins remain Unconfirmed until authorised reconciliation.  
**Trust:** a signed QR is validated, but physical presence is not independently proven.  
**Control:** institutions govern deadlines and roles subject to platform safeguards.  
**Reliability:** offline capture and later synchronisation are distinguishable states.  
**Accountability:** disputes and changes carry a traceable decision history.

## Architecture

- **Frontend:** Responsive PWA using semantic HTML, CSS and vanilla JavaScript; browser IndexedDB for offline queues, service worker for application shell.
- **Backend:** Python FastAPI, HTTP JSON endpoints, signed QR challenges, access checks.
- **Data:** SQLite for local demonstration, with synthetic sample workspace and classroom data.
- **Security demo:** Scrypt password hashes, opaque httpOnly cookies, CSRF checks, role checks, HMAC audit chain, encrypted offline teacher packs.
- **Hosting:** Render Blueprint for disposable synthetic-data-only preview; official institutional deployment needs further work.

## Demonstration path (around 5 minutes)

1. Launch the app using the README and log in as `teacher@attendease.local` with `Demo123!`.
2. Open **Sessions** and choose **Lecture 02 — Today** to see the roster and a session-specific QR.
3. In a separate browser profile, sign in as `student@attendease.local`. Choose **Check in** and paste the token copied by the teacher.
4. Sync the claim and show the server's accepted status, then demonstrate duplicate handling.
5. Switch back to the teacher to show the updated roster. Open **Lecture 01 — Finished** for reconciliation.
6. As a student, open **My records** to see provisional attendance and submit a correction request.
7. As `governor@attendease.local`, open **Cases** and review the dispute; as administrators, demonstrate a role draft approved by someone else.

## Running and verification

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-dev.txt
pytest -q
uvicorn server:app --reload --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. To simulate a publicly shared demonstration locally, use `ATTENDEASE_PUBLIC_DEMO=1` and a throwaway `ATTENDEASE_DB` path; registration and workspace creation will be disabled.

## Verified release checks

- 14 automated integration/regression tests passed locally on November 14, 2026.
- The application served `/api/health` successfully over HTTP in the local runtime.
- Browser visual automation was unavailable in this environment; manual mobile/desktop walkthrough is recommended before sharing a live demo.

## Honest limitations

This MVP does not yet deliver the whole planned enterprise platform. It is **not appropriate for real schoolchildren, official attendance records, regulated personal data, or a permanent production database**. Browser storage may be evicted; free-tier SQLite can reset; any visitor with published demo credentials can modify shared synthetic sample data. Cross-tenant security, production authentication, backups, migrations, incident response and accessibility testing need further work.

For installation, see `README.md`; for deployment, see `docs/DEPLOY_RENDER.md`; for detailed limitations, see `docs/SECURITY.md`.
