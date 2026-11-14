# AttendEase — GitHub redevelopment

This work is on a **review branch**, based on `upgrade/attendease-2-review`. It does **not** merge into `main`, change Vercel settings, connect to Neon, or modify attendance records.

## What is included
- Existing Flask and PostgreSQL app and the AttendEase 2.0 UI
- Teacher and superadmin dashboards, student records and bulk CSV imports
- QR duration 1–15 minutes, session expiration, duplicate prevention
- Manual present/absent/late correction and audit history
- Class and timetable management, reports and CSV export
- Correct roster counts, invalid-field validation, clearer QR feedback
- Database-independent API regression tests and GitHub Actions

## Important security constraints

**GitHub-only means code and CI live on GitHub, not the production server.**
GitHub Pages cannot securely host the Flask API or PostgreSQL. Keep database credentials in the hosting environment and never commit them.

The **anonymous Student ID check-in is not identity verification**. Someone can submit another student's ID or forward a QR link. Do not use as an authoritative university attendance system without a verified identity and presence policy. The QR check-in endpoint currently has no durable, distributed rate limit. GitHub Actions checks do not verify production database migrations or hosting.

No Neon database was accessed, backed up or migrated as part of this branch.

## Local development

Install Python 3.12+, then `pip install -r requirements.txt`.
Configure your own `DATABASE_URL`, `ADMIN_EMAIL`, and `ADMIN_PASSWORD` (16+ characters) in your local environment or a secure secret manager; never in version control.
Run `python app.py` to serve locally, or `python -m unittest discover -s tests -v` to run offline tests without a database.

## Before production

1. Review the original `UPGRADE_GUIDE.md`, especially legacy-student data not automatically converted.
2. Back up Neon and separately verify restoration.
3. Run a preview using a **separate test database** and test migration, login, teacher/class assignment, expiry, re-scan, correction and CSV reports.
4. Implement institutional student verification, QR anti-sharing controls and distributed rate limiting.
5. Review privacy, retention, access rights and audit controls for university student records.
6. Only after approval, merge and deploy through your existing hosting workflow.

## Rollback

Do not delete database tables. Restore the last working code deployment if preview validation fails. No destructive database migration is included in this branch.
