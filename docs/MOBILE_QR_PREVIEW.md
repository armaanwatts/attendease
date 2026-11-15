# Scanned QR when student attendance is disabled

The rotating QR can appear in an active class even if the student email/selfie check-in workflow has not yet been authorised and enabled.

- A mobile scan first validates the signed, short-lived QR and session time window.
- If `ATTENDEASE_SELFIE_CHECKIN_ENABLED=0`, or mandatory OTP is active but Resend credentials are missing, the API returns `preview_only: true` and an informational notice.
- In preview mode **no check-in ticket is issued, no OTP email is sent, no photo is requested or uploaded, and no attendance is recorded**. The phone hides the student entry steps and directs the student to teacher-assisted attendance.
- Public OTP and selfie POST endpoints remain protected by the server-side feature setting.
- Teachers may continue to test the projector and camera scanning safely with fictional data.

For actual use, the institution must authorise the purpose, photo capture and retention, and students must have an alternative method. Verify sender-domain email delivery, the scheduled erasure job, security review, and real-device flow before enabling `ATTENDEASE_SELFIE_CHECKIN_ENABLED=1`. Setting Resend credentials alone does not enable student selfie attendance.

This change **does not** activate student check-in.
