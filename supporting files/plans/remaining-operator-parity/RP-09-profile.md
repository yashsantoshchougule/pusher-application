# RP-09 — Profile

## Implementation prompt

The website’s profile email is editable. The application presents the auth provider’s sign-in identity. Add an optional editable contact email to the same profile field grid, preserve the provider-owned field, and keep profile density and keyboard order consistent with the workstation form.

1. Add reversible PostgreSQL migration 005 and matching SQLite create/upgrade logic. Store an empty optional value by default for existing profiles.
2. Use the normal authenticated profile GET, PUT and export. Validate syntax and length. An empty value clears it, while omitted edits preserve it. Keep contact data out of public and live telemetry paths.
3. Verify persistence and clearing, rejected invalid inputs, the existing sign-in identity, two-owner isolation, export, and an older SQLite schema upgrade. Run the full project test and build gates. PostgreSQL staging verification remains dependent on a working authorized database connection.

Rollback applies the paired down migration with the previous application version. Capture contact data first if it is needed for recovery.
