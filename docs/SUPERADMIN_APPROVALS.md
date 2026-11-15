# Super Admin internal approvals — teacher-only release

The **platform Super Admin** may approve every **internal** approval workflow in any workspace where their account has an active membership. This includes self-authored role drafts, self-assignment of custom role permissions, prior-decision attendance appeals, selfie review, class attendance finalisation and audited amendments. No second administrator is required.

The **Approvals** menu collects pending role drafts, open correction appeals and provisional/flagged selfie submissions from the current workspace. It links to existing review controls. It never mass-confirms flagged selfies and does not disclose photo bytes in queue responses.

## Boundaries

- Platform Super Admin **does not silently gain membership** in another institution; every action still requires active workspace membership.
- No Super Admin action represents independent verification of a university or grants legal authority to process real student records.
- Student privacy consent, opt-out alternatives, photo retention, QR validity, selfie-review requirements and finalised record amendment reasons remain mandatory.
- Approval and override decisions retain a named actor and audit event; specific overrides are flagged in the event payload.
- Normal workspace admins remain subject to the existing second-person and self-assignment restrictions.
- Current live Render application is NOT automatically changed when this feature branch is updated.
