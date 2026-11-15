# My Classes = My Teaching Timetable

Teachers should see **lessons they are assigned to teach on the selected date**, rather than every class or subject in the workspace.

## How it works

1. A teacher or authorised administrator creates a class/subject and assigns its teacher.
2. From **My Classes**, the assigned teacher selects **Add weekly lesson** and chooses class, weekday, start/end and optional room.
3. The dashboard opens on the institution's **current day** and shows only that teacher's assigned lessons in chronological order. Day / Week / Month controls change the selected date.
4. Selecting **Open class** opens the class-specific timetable; **Set attendance time** opens a session scheduling form with that lesson's time pre-filled.
5. Scheduled attendance windows and historic attendance are separate from recurring weekly lessons. Existing ad-hoc dated sessions still appear in a separate section on the dashboard.
6. On the class detail view, **Remove slot** deletes only a recurring timetable entry, not attendance history. Audit records document adds/deletions.

## Database and permissions

- Additive table: `teaching_timetable` (recurring weekday, local start/end, assigned class, room). No destructive migrations; existing classes, attendance, student email bindings and audit history remain untouched.
- The default `GET /api/workspaces/{id}/timetable` returns only timetable slots for the signed-in educator, based on `classes.teacher_id`. Administrators with permission can request `?include_all=true` to inspect all slots.
- `POST /api/workspaces/{id}/timetable` and `DELETE /api/workspaces/{id}/timetable/{slot_id}` require class-scoped `session.create` permission, a writable workspace and produce audit entries.
- Overlapping weekly lessons for the same assigned teacher and weekday are rejected. Do not infer daily teaching schedules solely from attendance sessions.
- The institution's timezone defines today's calendar date; the server returns it with the slots.

## Scope

Timetable slots repeat weekly. One-off cancellations, holidays, substitute teachers and changing semester schedules are not implemented in this iteration. Teachers may remove or replace slots, but removed slots have no effective-date versioning. The student QR / Resend OTP / selfie flow stays under its existing production safety switch.
