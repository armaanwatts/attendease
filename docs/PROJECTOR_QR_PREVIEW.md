# QR preview while student check-in is disabled

## Behavior

- When a scheduled attendance session is active, the authenticated teacher may open **Preview rotating QR on projector** even if `ATTENDEASE_SELFIE_CHECKIN_ENABLED=0` or Resend is not configured.
- The QR is an actual signed, rotating classroom link (refreshes every 30 seconds), useful for checking projection, scanning and layout.
- In preview mode, the teacher dashboard and projector prominently state **Preview only — student check-in disabled**.
- Public student check-in API remains disabled (`503`) and no selfie, email OTP or attendance record is collected. Scanning the preview shows the disabled feature message.
- The preview is only available to the authenticated class teacher/admin and only during the session's scheduled start/end times.
- After photo-collection authorization, retention/deletion controls, Resend delivery validation and phone testing, a separately approved deployment may enable the actual student check-in feature.

## Verification

`python -m pytest -q` and `node --check web/app.js && node --check web/projector.js` are the local checks. The regression test `test_projector_shows_preview_qr_without_enabling_student_checkin` verifies image delivery while student check-in stays forbidden.
