# AttendEase Submission Demo Checklist

Use **synthetic sample data only**. Tick items during the final live demonstration.

- [ ] Homepage and selected icon load; editorial desktop and mobile styling is readable.
- [ ] Sign in as teacher: `teacher@attendease.local` / `Demo123!`.
- [ ] Open *Lecture 02 — Today* and view roster and QR code.
- [ ] Sign in as student in another browser profile and submit copied challenge.
- [ ] Claim is saved locally first, then synchronised; the server confirms acceptance.
- [ ] Second claim receives review/duplicate handling rather than a second Present.
- [ ] Teacher can change manual attendance for a non-finalised record.
- [ ] *Lecture 01 — Finished* allows documented reconciliation.
- [ ] Student can view provisional attendance percentage range and file a correction request.
- [ ] Different authorised reviewer can approve/reject an appeal.
- [ ] Admin can draft a role; separate approver publishes it.
- [ ] CSV export includes Unconfirmed records and blocks spreadsheet-formula execution.
- [ ] Offline tab explains that resources must be preloaded, with unsupported camera browsers handled gracefully.
- [ ] Public demo registration/workspace creation blocked when `ATTENDEASE_PUBLIC_DEMO=1`.
- [ ] `/api/health` returns `ok: true`; automated suite returns 14 passed.

**Important:** On a public demo, visitors share sample accounts and disposable data. Do not invite anyone to enter real student information.
