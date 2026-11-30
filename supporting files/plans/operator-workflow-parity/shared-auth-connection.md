# Shared Pusher Auth configuration

The owner requested the same credentials used by the sibling Pusher checkout. The application's ignored backend and frontend environment files now match all 12 Auth settings defined by the website. The backend has the Supabase project URL, publishable and secret keys, JWKS URL, and Google and GitHub OAuth client IDs and secrets. The frontend has the Supabase URL and publishable key and both public OAuth client IDs. The website uses JWKS and has no separate JWT signing secret in its environment files.

Read-only verification returned HTTP 200 from Auth health, Auth settings, and JWKS. The hosted Auth settings reported that Google and GitHub are both enabled. A hosted operator sign-in and its callback still require a test account.

Hosted PostgreSQL is blocked. The sibling backend stores run data in its local SQLite database and does not supply a PostgreSQL connection URI. The connector returned permission denied for the sibling project. The application requires a complete verified-TLS pooler URI from that project in its ignored backend environment file. No hosted records or schema were changed.
