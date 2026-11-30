# OP-09 — Profile

Priority 9 in the [operator audit](source-audit.txt).

## Reference and baseline

The sibling Profile view presents a compact identity and device column beside its edit form, with the full name and username first, then email and role, organization and GitHub, avatar, labeled RAM slider, and operator notes. The app has the same data fields, a read-only Supabase sign-in email, numeric RAM entry, separate authenticator and data controls, and safe sign-out options.

## Execution prompt

1. Align the heading actions, display handle, identity details, field order, compact card spacing, edit icons, avatar guidance, and RAM scale with the sibling. Preserve local and cloud operator data and allow clearing optional profile fields intentionally.
2. Keep the Supabase identity email read-only and visibly distinguish it from editable profile metadata. Preserve the current authentication, profile resource defaults, MFA, sign-out, export, and deletion workflows. Preserve saved defaults and return real API errors to the operator.
3. Verify native edits, saving, reloading persisted data, and reverting unsaved changes in the disposable local browser. Run the profile/API tests and complete the application-wide documented gates. Record hosted-only Auth actions separately.

The existing profile model and auth configuration are sufficient. No migration is required.
