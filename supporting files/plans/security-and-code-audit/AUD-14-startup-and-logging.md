# AUD-14 Host limits, startup mode, and logging need defensive defaults

**Priority:** Should fix, fourteenth in [the master audit](00-master-audit.md).

## Implementation prompt

1. Validate supported modes and ensure CORS entries are exact web origins. Require configured HTTPS browser origins in production and reject malformed provider URLs without disclosing configuration values.
2. Disable raw access logs from the supported Uvicorn entry point. Log stable route templates and validated request IDs. Log exception class and code location without serializing arbitrary exception values or request content.
3. Sanitize failed persistence records so credentials are not retained in raw driver messages.
4. Apply the auth request limit and deletion state uniformly to explicit JWT verification. Coalesce requests to the public Auth health probe and keep the response free of provider internals.
5. Test invalid origin, mode, and exception handling with synthetic settings and values. Run final documentation and dependency gates and clearly record the frontend build outcome.
