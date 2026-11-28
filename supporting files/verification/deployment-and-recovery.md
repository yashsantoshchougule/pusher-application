# Deployment and recovery

The production topology uses one coordinator per active-run node, a separate Caddy console and proxy, and pooled Supabase PostgreSQL. Caddy preserves the public origin for REST and WebSocket upgrades. Its connection handler leaves streams open across normal idle periods. Static assets use immutable caching. API responses use `no-store`.

## Staging configuration

1. Create a staging Supabase project with its own PostgreSQL credentials, JWKS and OAuth callbacks. Use the managed pooler and a TLS-verified PostgreSQL connection. Configure the backend pool user with migration ownership and no client-role access to application tables.
2. Create the staging `.env` from the repository template. Set `PUSHER_DOMAIN` to the hostname and supply the staging Supabase configuration. Point the hostname at the staging host before starting the proxy. Allow inbound ports 80 and 443 for the proxy and certificate renewal.
3. Keep the proxy and backend on the dedicated application network. Compose trusts forwarded client addresses only from the proxy's configured IP. A network change requires updating both that entry and the assigned proxy address.
4. Use `docker compose config --quiet` to validate configuration without printing secrets. Build both images and retain the build digests with the staging release record. The image exposes the backend readiness probe on the internal network and serves the console through HTTPS.
5. Configure Supabase to allow the exact application origin and `/auth/recovery` callback. Enable the required email and OAuth providers. Keep backend service credentials out of frontend build arguments.

## Staging acceptance

- Check backend `/healthz` and `/readyz` through the proxy.
- Check email confirmation, OAuth, MFA enrollment, password recovery, and sign-out with test accounts.
- Verify the production sandbox stays disabled. Verify ownership on a staging target under your control. Check WSS telemetry, polling after a simulated disconnect, and stop behavior.
- Finish a small authorized run. Verify history, JSON and PDF downloads, before-and-after comparison, and isolation between two staging accounts.
- Record container memory and queue behavior under the project's approved staging capacity check. Attach run evidence before release sign-off.
- Record the image digests, database migration versions, measured results, and reviewer in the release record.

## Restore and rollback drill

1. Rehearse restoration from a known Supabase backup to a separate staging project. Record the checkpoint, the latest restored run, and measured recovery time.
2. Start fresh containers with the restored project's staging credentials. Confirm readiness and compare sample owner-scoped data and permanent Guard revocations with the expected checkpoint.
3. Rotate staging database and Auth credentials as the owner. Redeploy the affected services and verify readiness, sign-in, and the preserved data.
4. Rehearse DNS failover with a staging hostname. Confirm the certificate, account callbacks, and WebSocket upgrade at the replacement host.
5. Rehearse rollback by switching to the recorded previous image digests. Check schema compatibility first. Use a reviewed down migration when required and preserve security tombstones. Verify the previous console opens and passes the small staging smoke check.

**Evidence status:** These hosted checks require a staging host, a staging database, and recovery credentials. Record the date, environment, expected result, observed result, and operator for each completed drill.
