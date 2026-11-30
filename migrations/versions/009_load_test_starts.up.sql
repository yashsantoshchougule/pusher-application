CREATE TABLE load_test_starts (
    run_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES user_profiles(user_id) ON DELETE CASCADE,
    started_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX idx_load_test_starts_user_at ON load_test_starts (user_id, started_at DESC);
CREATE INDEX idx_load_test_starts_at ON load_test_starts (started_at);

INSERT INTO load_test_starts (run_id, user_id, started_at)
SELECT run_id, user_id, COALESCE(EXTRACT(EPOCH FROM started_at), created_at)
FROM test_runs
WHERE COALESCE(EXTRACT(EPOCH FROM started_at), created_at) > EXTRACT(EPOCH FROM NOW()) - 86400;

ALTER TABLE load_test_starts ENABLE ROW LEVEL SECURITY;
REVOKE ALL PRIVILEGES ON TABLE load_test_starts FROM PUBLIC;
DO $$
DECLARE
    grantee text;
BEGIN
    FOR grantee IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated', 'service_role')
    LOOP
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE load_test_starts FROM %I', grantee);
    END LOOP;
END $$;
