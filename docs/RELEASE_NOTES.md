# AttendEase 2.0 — Submission Release Notes

Date: November 14, 2026  
Release category: **Functional MVP / academic demonstration** (not institution-production-ready)

## Highlights

- Editorial-inspired warm-white and navy/sage visual identity with the selected typographic-free education/attendance icon.
- Multi-role and multi-workspace flows, signed QR validation, offline queues, reconciliation and corrections.
- Public demo mode disables arbitrary registration and workspace creation.
- Security hardening: safer API cache policies and response headers, transactional check-in claim processing, role catalogue visibility restricted to authorised members, and neutralisation of spreadsheet formula strings in CSV exports.
- Expanded regression suite: 14 passing tests, including tenancy, demo restrictions, claims, appeal review, permission boundaries and CSV injection protection.
- Complete submission overview, scripted demo walkthrough and Render deployment configuration.

## Not in this release

Verified institution onboarding, enterprise recovery/MFA/SSO, fully governed post-report locks and amendments, guardian access, persistent multi-tenant PostgreSQL, audit export hardening and production compliance.

## Repository protection

The existing GitHub `main` branch has not been modified. Publish this package as a new branch named `attendease-v2-submission` when ready.
