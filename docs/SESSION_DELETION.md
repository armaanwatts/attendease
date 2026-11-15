# Deleting accidental attendance windows

Teachers need a simple way to remove an accidental duplicate attendance session.

- From the class timetable / session page, select **Delete** and confirm.
- The server requires the assigned class teacher or authorised admin (`session.manage`); cross-workspace access is blocked.
- Deletion is allowed only when no attendance, legacy QR claims, submitted selfies, appeals, or issued email-verification challenges exist.
- A deleted session is marked `cancelled` and removed from normal teacher session lists; the database row and audit event remain for traceability. This prevents losing academic records.
- A cancelled session cannot be opened for check-in or manual attendance.
- Creating a second attendance window with exactly the same class, start and stop times is rejected (HTTP 409).
- Sessions with student activity are **not** eligible for deletion. Correct records through the existing audited workflow instead.

`DELETE /api/sessions/{sid}` returns 200 for a safe removal, 409 when student activity exists, 410 for an already cancelled session, and 403 for an unauthorized teacher.

The endpoint does not delete historical student data and does not modify the recurring teaching timetable.
