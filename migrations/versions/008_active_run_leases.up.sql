CREATE TABLE load_run_leases (
    user_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE,
    guard_id TEXT NOT NULL,
    owner_digest TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE INDEX idx_load_run_leases_expiry ON load_run_leases (expires_at);
ALTER TABLE load_run_leases ENABLE ROW LEVEL SECURITY;
REVOKE ALL PRIVILEGES ON TABLE load_run_leases FROM PUBLIC;
DO $$
DECLARE
    grantee text;
BEGIN
    FOR grantee IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated', 'service_role')
    LOOP
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE load_run_leases FROM %I', grantee);
    END LOOP;
END $$;
