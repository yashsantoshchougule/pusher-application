# SUP-02 — Blocked on hosted access

The supplied PostgreSQL URI contains [YOUR-DATABASE-PASSWORD] in its password field. The publishable key configures the browser and the public Auth health integration. It grants no PostgreSQL connection or project management access.

The connected Supabase account did not list the requested project. Its project metadata, table list, and security advisor returned permission denied. The desktop browser surface was unavailable. The execution environment did not resolve either the provided hostname or the general Supabase website, so the DNS observation does not establish whether the project URL is invalid.

The PostgreSQL migration, ownership, role permissions, Guard transaction, and rollback checks passed in PGlite. No hosted migration, PostgreSQL login, or authenticated Supabase request was verified.

Open the requested project in the Supabase Dashboard and copy its complete PostgreSQL pooler URI into the private local .env field DATABASE_URL. Reconnect the Supabase integration under a project-authorized account if the project is still missing from its list so that the live schema can be inspected. The migration runner and additional checks are listed in the plan.

[Supabase connection guide](https://supabase.com/docs/guides/database/connecting-to-postgres)
