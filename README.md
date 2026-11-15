# AttendEase 2.0 — Simple Teacher Dashboard / QR + Email OTP + Selfie

**Controlled university pilot, not production certified.** This release simplifies the teacher workflow and preserves existing PostgreSQL data. QR/selfie check-in remains disabled unless the production safety prerequisites are satisfied.

Teacher: **My Classes → class timetable (Day/Week/Month) → attendance start/stop window → projector QR → aggregate live checked-in count**.

Student: **QR scan → student ID → Resend code to teacher-assigned email → verify code → live camera selfie → provisional submission**. No student login, workspace or dashboard. No arbitrary email recipient allowed.

## Run locally

```sh
python -m pip install -r requirements-dev.txt
export ATTENDEASE_DEMO_SEED=1
export ATTENDEASE_SELFIE_CHECKIN_ENABLED=0
python -m uvicorn server:app --host 127.0.0.1 --port 8000
```

## Configuration

- `DATABASE_URL`: persistent PostgreSQL (the existing Neon project for deployed preview)
- `ATTENDEASE_SECRET`: durable secret (required for signed QR, sessions, encrypted selfies)
- `RESEND_API_KEY`: private Resend sending API key
- `ATTENDEASE_FROM_EMAIL`: verified sender, e.g. `AttendEase <verify@theinnovationcircle.online>`
- `ATTENDEASE_STUDENT_EMAIL_OTP_REQUIRED=1` (mandatory under production guard; default 1)
- `ATTENDEASE_SELFIE_CHECKIN_ENABLED=0` (disabled by default; do not enable for real students before university approval)
- `ATTENDEASE_SELFIE_RETENTION_HOURS=48` (on-demand expiration; needs scheduled deletion)

Original admin, audit, academic reports, role controls, and previous attendance data remain. The teacher-first UI hides advanced review menus rather than deleting history.

## Verification

`python -m pytest -q` and `node --check` for all scripts.

For implementation, threats, data handling and rollout requirements, see `docs/SIMPLE_TEACHER_WORKFLOW.md`.

## Daily teaching timetable

**My Classes** now means lessons the signed-in teacher has to teach on the selected day, not all subjects they have ever created. Teachers add recurring weekly lesson slots, then navigate Day / Week / Month views. Attendance windows and projector QRs are opened separately from each lesson. See `docs/DAILY_TIMETABLE.md`.

## Accidental attendance session deletion

Teachers can delete an accidentally scheduled **empty attendance window** from the class timetable with a confirmation dialog. The backend marks it `cancelled` and preserves the audit trail instead of erasing rows. If a student has started email verification, checked in, or an attendance entry/appeal exists, deletion is refused with a clear error. Exact duplicate time windows for the same class are rejected on creation. See `docs/SESSION_DELETION.md`.

The projector status response distinguishes `email_configured` from `student_checkin_enabled`. The former means credentials are present, **not** that a real Resend delivery has been verified.

Regression check: `python -m pytest -q` — 34 tests passed locally; JavaScript syntax checked with `node --check`.
