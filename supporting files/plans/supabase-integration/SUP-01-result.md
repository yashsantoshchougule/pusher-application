# SUP-01 — Resolved

The supplied project URL, frontend-safe key, and JWKS URL are in the ignored .env files. The backend DATABASE_URL is empty pending the real pooler connection string. A hosted launch now refuses a missing or example database password before connecting, and offline mode clears both backend and frontend Supabase settings.

The full Python suite passed 56 tests, the frontend Node suite passed 6 tests, and the production build and document checks passed. The online launcher refused an empty DATABASE_URL through its normal entry point. The offline smoke passed with the local hosted configuration in place. It confirmed the hosted Auth connection is disabled in offline mode, verified the local sandbox, completed a three-step journey and a small run, and exported JSON and PDF.
