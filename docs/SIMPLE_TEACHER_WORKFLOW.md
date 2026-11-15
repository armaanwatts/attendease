# AttendEase — simple teacher workflow (release candidate)

## The entire product in five actions

1. **Teacher signs in → My Classes.** Only classes accessible to that teacher are shown, plus Create Class.
2. **Select class → timetable.** Day/week/month view lists scheduled attendance windows. Teacher can click a day and set start/stop times. Dates use the teacher's browser time zone; the server stores UTC timestamps.
3. **When attendance opens → Display on Projector.** Full-screen page presents a rotating QR (every 30 seconds) and a live *checked-in / enrolled* counter, updated approximately every 2.5 seconds. It never exposes students' names, email addresses, photos, codes or attendance history. Projector is authenticated to teacher accounts.
4. **Student scans QR → enters their registered student ID.** The server looks up the exact class roster entry and sends a six-digit one-time code only to its teacher-assigned email through Resend. Students cannot specify a destination email. Invalid or unassigned IDs receive no code. The QR is short-lived; the check-in ticket can last at most 12 minutes and cannot outlive the scheduled stop time. Email OTP is valid for at most five minutes; attempts and requests are rate-limited. No student login or workspace is required.
5. **Student verifies OTP → camera selfie → Submit.** The camera step is hidden until the *server* verifies the OTP. Submission also checks OTP verification and roster/student-ID binding server-side, checks consent, restricts to active time, consumes the ticket, rejects duplicate check-in, encrypts the selfie and records a provisional attendance entry. Teacher reviews exceptions and finalises attendance later.

## Roster management

Each roster member must have a unique student ID and an email assigned by their teacher. Existing roster records stay intact but do not receive OTPs until an email is assigned. An authorised teacher can add a student or update the email for their own class. All changes are audited. Avoid wrong-email assignments by validating the roster with students before class. No code is ever mailed to a student-selected destination.

## Minimal interface

Primary navigation: **My Classes**, **Reports**, and **Settings** (admin only). Existing governance, historic appeals, roles, and administrative audit capabilities remain in the backend but are not shown as primary teacher navigation. Existing data and history are not deleted.

## Privacy and security notes

- **Email OTP proves control of an assigned mailbox, not physical presence.** Students may forward OTPs or QR photos. A selfie alone does not establish identity; no facial recognition is used. Teachers should spot-check suspicious cases and provide a manual alternative.
- Live QR and aggregate counts never contain personally identifiable student data; the projector is accessible only to authorised teachers.
- Student email addresses are privately stored in the existing database. Codes are HMAC hashed and bound to the check-in ticket and student roster entry. Backend enforcement is mandatory; hiding the selfie camera alone is insufficient.
- Selfies are AES-GCM-encrypted and accessible only to authorised teacher endpoints. Expiration is handled on requests; a scheduled deletion job, data protection assessment, opt-out alternative, and university authorisation are still required before real student data is processed.
- The existing signed rotating QR and CSRF/origin protections are preserved.
- `ATTENDEASE_STUDENT_EMAIL_OTP_REQUIRED=1` is mandatory under `ATTENDEASE_PRODUCTION=1` and defaults on.
- `ATTENDEASE_SELFIE_CHECKIN_ENABLED=0` remains the default. It must not be enabled for real users before institutional approval, verified Resend configuration, retention, security, and operational testing.
- `RESEND_API_KEY` and `ATTENDEASE_FROM_EMAIL` must be configured privately on Render. Never include the API key in GitHub or the frontend. Use a verified sender domain, e.g. `verify@theinnovationcircle.online`, only after Resend reports the domain verified.
- Free Render/Neon is a testing environment, **not a production-authorised university attendance system**.

## Testing

`python -m pytest -q` and `node --check web/app.js web/checkin.js web/projector.js` (invoke node separately for each file).

The check-in email flow uses a mocked provider in automated tests. End-to-end sender/delivery tests and camera QA on actual mobile devices remain outstanding.
