# Supabase integration

| ID | Priority | Issue | Acceptance |
| --- | --- | --- | --- |
| SUP-01 | Must Fix | Project settings are missing from the local app | Wire the supplied public URL, key, and JWKS URL. Keep hosted startup fail-closed when credentials are absent and keep the loopback sandbox independent. |
| SUP-02 | Must Fix | Hosted database and Auth require verification | Inspect the named hosted project, run the existing migration ledger against its managed PostgreSQL, verify role isolation and Auth, and record the results. |

The connected Supabase organization exposes two projects. Neither matches the provided reference. Project metadata, table inspection, and the security advisor all returned permission denied for the requested project. No local PostgreSQL credentials were already configured. The supplied direct URI contains a password placeholder.
