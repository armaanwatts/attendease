# Teacher-managed allowed emails for attendance verification

Teachers manage the recipients in **Class timetable → Class roster**. Students do not create accounts or choose where their attendance code is delivered.

- Add a student with **name, Student ID and assigned email**.
- For an existing student, use **Edit email**.
- For multiple existing roster students, choose **Import allowed emails** and paste:

```csv
Student ID,Email
STU001,student1@example.com
STU002,student2@example.com
```

The import accepts 1–300 rows, checks that every student belongs to the teacher's selected class, and applies all valid changes atomically. Invalid or duplicate IDs and duplicate email recipients cause the entire import to fail. Email recipients are unique per workspace, and no email is sent at import time.

At check-in, the student provides their Student ID. The server retrieves its assigned email from the class roster and sends the OTP **only** to that email. The public check-in endpoint ignores caller-supplied recipient addresses. Changing the assigned address invalidates outstanding and previously verified unused classroom OTP challenges for that student.

Teacher permissions remain scoped to assigned classes; audit logs record changes without storing the recipient address in the audit payload. An OTP confirms email access, not presence in the classroom.

Student QR and selfie check-in remain controlled by the separate feature flag `ATTENDEASE_SELFIE_CHECKIN_ENABLED`, which must not be enabled before institutional authorisation, consent safeguards and device testing. Verified Resend delivery is still a separate prerequisite.
