# Deployment and recovery

The production topology uses one coordinator per active-run node, a separate Caddy console and proxy, and pooled Supabase PostgreSQL. Caddy preserves the public origin for REST and WebSocket upgrades. Its connection handler leaves streams open across normal idle periods. Static assets use immutable caching. API responses use `no-store`.

The optional `compose.split.yaml` verification override routes load, journey dry-run, capacity, traffic profiles, and account deletion to one private dedicated coordinator. Other API requests go to the regular backend. Keep the baseline single-backend configuration for release until split deployment acceptance passes. Moving a live session across multiple load coordinators requires the worker assignment and private telemetry transport described in the production readiness plan.

## Staging configuration

1. Create a staging Supabase project with its own PostgreSQL credentials, JWKS and OAuth callbacks. From Supabase Connect, choose **Session pooler** on port `5432` and append `?sslmode=verify-full`. Use a staging pool user with migration ownership and keep client roles out of application tables.
2. On the dedicated Linux VM, create `.env.staging.local` from the repository template using the staging secret store and restrict it to the deployment account (`chmod 600 .env.staging.local`). Set `PUSHER_DOMAIN` to a staging subdomain you control or a provider-assigned hostname that routes to the VM. Use the staging Auth URL, JWKS URL, publishable key, secret key, and PostgreSQL connection. Route inbound TCP ports 80 and 443 to Caddy and keep port 8000 private. Verify the hostname resolves to the staging VM before starting the proxy.
3. Keep the proxy and backend on the dedicated application network. Compose trusts forwarded client addresses only from the proxy's configured IP. A network change requires updating both that entry and the assigned proxy address.
4. Configure Supabase to use the staging HTTPS Site URL and allow the exact `/` and `/auth/recovery` redirect URLs. Enable staging email delivery and separate Google and GitHub OAuth apps. Configure each OAuth app with the callback URL displayed by the staging Supabase project. Keep backend service credentials out of frontend build arguments.
5. From the reviewed checkout on the staging VM, validate the resolved Compose configuration. Repeat with `--up` after preflight to build and start. Record the reviewed Git revision and both immutable image IDs or registry digests with the results. The backend readiness probe runs on the internal network and the console is served through HTTPS.
6. Set the optional `PUSHER_OPS_ALERT_WEBHOOK` on the backend to a staging collector. Verify the collector accepts the redacted JSON payload before enabling production delivery. Set the Linux backend and worker descriptor limits to the values checked in Compose.

```sh
python3 'supporting files/testing/verification/staging_preflight.py' \
  --hostname "$STAGING_HOST" \
  --staging-project-ref "$STAGING_PROJECT_REF" \
  --production-project-ref "$PRODUCTION_PROJECT_REF"
```

These three arguments are identifiers. The script reads credentials from `.env.staging.local` and prints only check results. Use `docker ps --filter label=com.docker.compose.project=pusher-staging` to find the containers and `docker inspect --format '{{.Image}}' CONTAINER_ID` to record each image ID. For rollback, use the recorded previous image IDs or registry digests after confirming schema compatibility.

After setup, run the same command with `--check-database` using the project's Python environment. It checks the verified TLS connection, exact migration ledger, table row-level security, and client-role privileges in a read-only transaction. This check can also run from a trusted machine with staging pooler access. Record the result before the two-account browser isolation check.

## Staging acceptance

- Check backend `/healthz` and `/readyz` through the proxy.
- Check email confirmation, OAuth, MFA enrollment, password recovery, and sign-out with test accounts.
- Verify the production sandbox stays disabled. Verify ownership on a staging target under your control. Check WSS telemetry, polling after a simulated disconnect, and stop behavior.
- Finish a small authorized run. Verify history, JSON and PDF downloads, before-and-after comparison, and isolation between two staging accounts.
- Record container memory and queue behavior under the project's approved staging capacity check. Attach run evidence before release sign-off.
- Record the image digests, database migration versions, measured results, and reviewer in the release record.
- Confirm the account provider checks with separate synthetic users. Record email signup and recovery, Google and GitHub sign-in, TOTP, and account-deletion outcomes separately.
- Record the configured database backup interval and the measured age of restored data alongside recovery time. Use a staging-only alert receiver for forced alert checks.

## External monitoring

Set the GitHub Actions repository variable `PUSHER_STAGING_ORIGIN` to the exact staging HTTPS origin and the secret `PUSHER_STAGING_ALERT_WEBHOOK` to its private alert receiver. Run **Staging uptime** manually once, then confirm the scheduled workflow runs on the default branch. This periodic check probes `/healthz` and `/readyz` from outside the staging network. It supplements host alerts and can run late during GitHub Actions demand. [Scheduled workflow guidance](https://docs.github.com/en/actions/how-tos/troubleshoot-workflows)

For delivery acceptance, use an isolated check origin under your control that can return an unhealthy readiness response. Verify the run fails, the collector receives `staging_uptime_failed`, and the event contains only fixed endpoint names. Restore the workflow variable to the staging origin and verify a clean check. With `PUSHER_OPS_ALERT_WEBHOOK` on the backend pointed at the staging receiver, confirm an authenticated render failure sends `frontend_render_failure` with only a workspace view name.

## Restore and rollback drill

1. Rehearse restoration from a known Supabase backup to a separate staging project. Record the checkpoint, the latest restored run, and measured recovery time.
2. Start fresh containers with the restored project's staging credentials. Confirm readiness and compare sample owner-scoped data and permanent Guard revocations with the expected checkpoint.
3. Rotate staging database and Auth credentials as the owner. Redeploy the affected services and verify readiness, sign-in, and the preserved data.
4. Rehearse DNS failover with a staging hostname. Confirm the certificate, account callbacks, and WebSocket upgrade at the replacement host.
5. Rehearse rollback by switching to the recorded previous image digests. Check schema compatibility first. Use a reviewed down migration when required and preserve security tombstones. Verify the previous console opens and passes the small staging smoke check.

**Evidence status:** These hosted checks require a staging host, a staging database, and recovery credentials. Record the date, environment, expected result, observed result, and operator for each completed drill.
