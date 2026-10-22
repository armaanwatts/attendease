# AttendEase in-place upgrade — Vercel + Neon

This is a source-code upgrade for your **existing** AttendEase repository and existing Neon PostgreSQL database. It does not wipe or drop existing tables.

## Before you deploy
1. Back up Neon using its database backup/export functionality (or a tested `pg_dump`).
2. Record the currently working Vercel deployment and keep it available for rollback.
3. Confirm your existing Vercel environment variables: DATABASE_URL, ADMIN_EMAIL, ADMIN_PASSWORD. Do not put their values in GitHub.
4. Review the security limitations below before entering official student records.

## Upload
Replace `app.py`, `index.html`, and `requirements.txt` in the repository. Add `icon-192.png`, `icon-512.png`, and `sw.js`.
The old `server.py` and `setup_superadmin.py` are unused by Vercel; remove them only after verifying the new version works.

On the first API request of a newly started server instance, the app creates several *additional* tables with `CREATE TABLE IF NOT EXISTS` and adds `lecture_label` to the sessions table. It never drops existing tables. Initial request may be slow. For production, move this migration into an explicit one-time migration run instead of doing schema checks per cold start.

## Pilot smoke test
1. Log in as Super Admin and verify teacher list.
2. Assign a class to a teacher using Assignments.
3. Log in as the teacher; create a class, import 2-3 test students with CSV headers `student_id,name,course,batch`.
4. Start a 1-minute session, scan the QR in a private/incognito phone browser, enter an enrolled student ID, and confirm attendance.
5. Scan the same QR again to see **Already marked present**.
6. Try an unknown student ID and check it is rejected.
7. Wait for expiration and verify new check-ins are rejected.
8. Mark another student Late manually; edit to Present; inspect correction history.
9. Open Reports and export a CSV; check the attendance percentages.
10. Restart a fresh browser and confirm the data persists in Neon.

## Behavior and limitations
- QR duration is selectable from 1–15 minutes; the server enforces expiry.
- QR student check-in is anonymous and requires **Student ID only**, as requested. IDs can be shared, so this does NOT prove physical presence. Do not use without institutional permission and additional safeguards for high-stakes attendance.
- Teachers manage rosters for classes assigned to them; Super Admin can change class-teacher assignments. Super Admin cannot yet edit arbitrary historical attendance directly from a dedicated global attendance view.
- An unmarked student is treated as absent in finalized/expired session reports, without writing an explicit absence row.
- Manual Present, Absent, Late changes are logged; Late counts as attended in percentage calculations.
- Student CSV upload works; `.xlsx` files must first be exported as `.csv` in Excel.
- A basic PWA manifest and home-screen icons are included. Offline attendance is not supported.
- Older student-user attendance stays intact in legacy tables but is not merged into the new Student ID reports; migrate/align old students before relying on historical totals.
- No e-mail alerts or push notifications; low attendance is highlighted in reports.
- No QR check-in rate limiter is implemented. Add rate limiting / student verification before official university use.

## Performance
The frontend loads initial teacher data in parallel and does not refetch every page on every navigation. This should improve perceived navigation speed. Database connections are still opened per API call: measure Vercel function duration and Neon query latency after deploy. Performance is **not guaranteed** on serverless/free plans.

## Rollback
If deployment errors occur, promote the previous working Vercel deployment. The additive new database tables can remain in Neon; don't delete data. Do not revert schema destructively.
