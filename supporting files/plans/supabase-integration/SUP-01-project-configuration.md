# SUP-01 — Project settings are missing from the local app

Must Fix. [Master](MASTER.md). Put the user-supplied publishable settings in the ignored backend and frontend local env files. Preserve the backend migration runner and its PostgreSQL pool. Add an explicit startup requirement for PostgreSQL in a local environment that is configured for hosted use. A missing DSN must fail before startup. Offline mode must explicitly opt out and isolate the frontend and backend from the hosted settings. Cover the startup requirement with regression tests and re-run the loopback flow and production build.

The hosted DSN must come from the matching Supabase Connect dialog and include verified TLS as documented by Supabase. Store the actual DSN only in the project env or a workstation secret store. Schema changes remain versioned.

[Supabase PostgreSQL connection documentation](https://supabase.com/docs/guides/database/connecting-to-postgres)
